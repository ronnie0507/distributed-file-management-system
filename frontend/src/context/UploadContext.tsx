import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useAuth } from "./AuthContext";
import { useToast } from "./ToastContext";
import { ApiError, cancelUpload, uploadFileWithProgress } from "../lib/api";

export const MAX_UPLOAD_BYTES = 1024 * 1024 * 1024;

type VersionTarget = { fileId: string; expectedVersion: number };

export interface UploadTask {
  id: string;
  file: File;
  folderId: string | null;
  progress: number;
  versionTarget?: VersionTarget;
  status: "queued" | "uploading" | "completed" | "failed" | "cancelled";
  error?: string;
}

interface UploadContextValue {
  tasks: UploadTask[];
  uploadRevision: number;
  enqueueUploads: (files: File[], folderId?: string | null) => void;
  enqueueVersion: (file: File, target: VersionTarget) => void;
  retryTask: (taskId: string) => void;
  cancelTask: (taskId: string) => void;
  clearCompleted: () => void;
}

const UploadContext = createContext<UploadContextValue | null>(null);

async function waitForUploadRetry(error: unknown, signal: AbortSignal) {
  if (!(error instanceof ApiError) || (error.status !== 429 && error.status !== 503)) {
    throw error;
  }
  const delay = error.retryAfterSeconds ?? 1;
  if (delay > 15) throw error;
  signal.throwIfAborted();
  await new Promise<void>((resolve, reject) => {
    const cancel = () => {
      window.clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = window.setTimeout(() => {
      signal.removeEventListener("abort", cancel);
      resolve();
    }, delay * 1000 + Math.random() * 400);
    signal.addEventListener("abort", cancel, { once: true });
  });
}

export function UploadProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  return <AccountUploads key={user?.user_id ?? "signed-out"}>{children}</AccountUploads>;
}

function AccountUploads({ children }: { children: ReactNode }) {
  const { accessToken } = useAuth();
  const { pushToast } = useToast();
  const [tasks, setTasks] = useState<UploadTask[]>([]);
  const [uploadRevision, setUploadRevision] = useState(0);
  const controllersRef = useRef<Map<string, AbortController>>(new Map());

  useEffect(() => {
    const active = controllersRef.current;
    return () => active.forEach((controller) => controller.abort());
  }, []);

  const runUpload = useCallback(
    async ({ id: taskId, file, folderId, versionTarget }: UploadTask) => {
      if (controllersRef.current.has(taskId)) return;
      if (!accessToken) {
        setTasks((prev) =>
          prev.map((t) =>
            t.id === taskId
              ? { ...t, status: "failed", error: "Session expired. Sign in again." }
              : t,
          ),
        );
        return;
      }

      if (file.size === 0) {
        setTasks((prev) =>
          prev.map((t) =>
            t.id === taskId
              ? { ...t, status: "failed", error: "Empty files (0 bytes) cannot be uploaded." }
              : t,
          ),
        );
        pushToast("error", `${file.name}: Empty files cannot be uploaded.`);
        return;
      }

      if (file.size > MAX_UPLOAD_BYTES) {
        setTasks((prev) =>
          prev.map((t) =>
            t.id === taskId
              ? { ...t, status: "failed", error: "Exceeds the 1 GiB file size limit." }
              : t,
          ),
        );
        pushToast("error", `${file.name}: Exceeds the 1 GiB limit.`);
        return;
      }

      const controller = new AbortController();
      controllersRef.current.set(taskId, controller);

      const transfer = () => uploadFileWithProgress(accessToken, file, taskId, {
        folderId,
        versionTarget,
        signal: controller.signal,
        onProgress: (percent) => {
          setTasks((prev) =>
            prev.map((t) => (t.id === taskId ? { ...t, progress: Math.max(t.progress, percent) } : t)),
          );
        },
      });
      try {
        try {
          await transfer();
        } catch (error) {
          await waitForUploadRetry(error, controller.signal);
          await transfer();
        }
        setTasks((prev) =>
          prev.map((t) =>
            t.id === taskId ? { ...t, progress: 100, status: "completed" } : t,
          ),
        );
        setUploadRevision((r) => r + 1);
        pushToast("success", `Uploaded ${file.name}`);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          void cancelUpload(accessToken, taskId).catch(() => {
            // The server expires uncommitted sessions even if cancellation cannot be delivered.
          });
          setTasks((prev) =>
            prev.map((t) =>
              t.id === taskId ? { ...t, status: "cancelled", error: "Cancelled" } : t,
            ),
          );
        } else {
          const msg = err instanceof Error ? err.message : "Upload failed.";
          setTasks((prev) =>
            prev.map((t) =>
              t.id === taskId ? { ...t, status: "failed", error: msg } : t,
            ),
          );
          pushToast("error", `${file.name}: ${msg}`);
        }
      } finally {
        controllersRef.current.delete(taskId);
      }
    },
    [accessToken, pushToast],
  );

  const enqueueUploads = useCallback(
    (files: File[], folderId: string | null = null) => {
      const newTasks: UploadTask[] = files.map((file) => ({
        id: crypto.randomUUID(),
        file,
        folderId,
        progress: 0,
        status: "queued",
      }));
      setTasks((prev) => [...prev, ...newTasks]);
    },
    [],
  );

  const enqueueVersion = useCallback((file: File, versionTarget: VersionTarget) => {
    const task: UploadTask = {
      id: crypto.randomUUID(), file, versionTarget, folderId: null,
      progress: 0, status: "queued",
    };
    setTasks((previous) => [...previous, task]);
  }, []);

  useEffect(() => {
    const slots = 3 - controllersRef.current.size;
    if (slots <= 0) return;
    const next = tasks.filter((task) => task.status === "queued").slice(0, slots);
    if (next.length === 0) return;
    setTasks((previous) => previous.map((task) =>
      next.includes(task) ? { ...task, status: "uploading" } : task,
    ));
    for (const task of next) void runUpload(task);
  }, [tasks, runUpload]);

  const retryTask = useCallback(
    (taskId: string) => {
      const existing = tasks.find((t) => t.id === taskId);
      if (!existing || controllersRef.current.has(taskId)) return;
      const retry = existing.status === "cancelled" ? { ...existing, id: crypto.randomUUID() } : existing;
      setTasks((prev) =>
        prev.map((t) =>
          t.id === taskId
            ? { ...retry, progress: 0, status: "queued", error: undefined }
            : t,
        ),
      );
    },
    [tasks],
  );

  const cancelTask = useCallback((taskId: string) => {
    const controller = controllersRef.current.get(taskId);
    if (controller) {
      controller.abort();
    } else {
      setTasks((previous) => previous.map((task) =>
        task.id === taskId && task.status === "queued" ? { ...task, status: "cancelled" } : task,
      ));
    }
  }, []);

  const clearCompleted = useCallback(() => {
    setTasks((prev) => prev.filter((t) => t.status === "uploading" || t.status === "queued"));
  }, []);

  const value = useMemo(
    () => ({
      tasks,
      uploadRevision,
      enqueueUploads,
      enqueueVersion,
      retryTask,
      cancelTask,
      clearCompleted,
    }),
    [tasks, uploadRevision, enqueueUploads, enqueueVersion, retryTask, cancelTask, clearCompleted],
  );

  return <UploadContext.Provider value={value}>{children}</UploadContext.Provider>;
}

export function useUploads(): UploadContextValue {
  const ctx = useContext(UploadContext);
  if (!ctx) throw new Error("useUploads must be used within an UploadProvider");
  return ctx;
}
