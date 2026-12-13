import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useAuth } from "./AuthContext";
import { useToast } from "./ToastContext";
import { uploadFileWithProgress } from "../lib/api";

export const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;

export interface UploadTask {
  id: string;
  file: File;
  folderId: string | null;
  progress: number;
  status: "uploading" | "completed" | "failed" | "cancelled";
  error?: string;
}

interface UploadContextValue {
  tasks: UploadTask[];
  uploadRevision: number;
  enqueueUploads: (files: File[], folderId?: string | null) => void;
  retryTask: (taskId: string) => void;
  cancelTask: (taskId: string) => void;
  clearCompleted: () => void;
}

const UploadContext = createContext<UploadContextValue | null>(null);

export function UploadProvider({ children }: { children: ReactNode }) {
  const { accessToken } = useAuth();
  const { pushToast } = useToast();
  const [tasks, setTasks] = useState<UploadTask[]>([]);
  const [uploadRevision, setUploadRevision] = useState(0);
  const controllersRef = useRef<Map<string, AbortController>>(new Map());

  const runUpload = useCallback(
    async (taskId: string, file: File, folderId: string | null) => {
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
              ? { ...t, status: "failed", error: "Exceeds 25 MB maximum file size." }
              : t,
          ),
        );
        pushToast("error", `${file.name}: Exceeds 25 MB limit.`);
        return;
      }

      const controller = new AbortController();
      controllersRef.current.set(taskId, controller);

      try {
        await uploadFileWithProgress(accessToken, file, {
          folderId,
          signal: controller.signal,
          onProgress: (percent) => {
            setTasks((prev) =>
              prev.map((t) => (t.id === taskId ? { ...t, progress: percent } : t)),
            );
          },
        });
        setTasks((prev) =>
          prev.map((t) =>
            t.id === taskId ? { ...t, progress: 100, status: "completed" } : t,
          ),
        );
        setUploadRevision((r) => r + 1);
        pushToast("success", `Uploaded ${file.name}`);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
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
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        file,
        folderId,
        progress: 0,
        status: "uploading",
      }));
      setTasks((prev) => [...newTasks, ...prev]);
      for (const t of newTasks) {
        void runUpload(t.id, t.file, t.folderId);
      }
    },
    [runUpload],
  );

  const retryTask = useCallback(
    (taskId: string) => {
      const existing = tasks.find((t) => t.id === taskId);
      if (!existing) return;
      setTasks((prev) =>
        prev.map((t) =>
          t.id === taskId
            ? { ...t, progress: 0, status: "uploading", error: undefined }
            : t,
        ),
      );
      void runUpload(taskId, existing.file, existing.folderId);
    },
    [tasks, runUpload],
  );

  const cancelTask = useCallback((taskId: string) => {
    const controller = controllersRef.current.get(taskId);
    if (controller) {
      controller.abort();
    }
  }, []);

  const clearCompleted = useCallback(() => {
    setTasks((prev) => prev.filter((t) => t.status === "uploading"));
  }, []);

  const value = useMemo(
    () => ({
      tasks,
      uploadRevision,
      enqueueUploads,
      retryTask,
      cancelTask,
      clearCompleted,
    }),
    [tasks, uploadRevision, enqueueUploads, retryTask, cancelTask, clearCompleted],
  );

  return <UploadContext.Provider value={value}>{children}</UploadContext.Provider>;
}

export function useUploads(): UploadContextValue {
  const ctx = useContext(UploadContext);
  if (!ctx) throw new Error("useUploads must be used within an UploadProvider");
  return ctx;
}
