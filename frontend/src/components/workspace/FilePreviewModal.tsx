import { PresentationPreview } from "./PresentationPreview";
import { useEffect, useState } from "react";
import { Download, FileWarning, Loader2, X } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { downloadFileBlob } from "../../lib/api";
import {
  formatBytes,
  getEffectiveMime,
  getFileCategory,
  isPreviewSupported,
} from "../../lib/format";
import type { FileItem } from "../../types/dfms";

export function FilePreviewModal({
  file,
  onClose,
  onDownload,
}: {
  file: FileItem | null;
  onClose: () => void;
  onDownload: (file: FileItem) => void;
}) {
  const { accessToken } = useAuth();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [objectUrl, setObjectUrl] = useState<string | null>(null);
  const [deck, setDeck] = useState<Blob | null>(null);
  const [textContent, setTextContent] = useState<string | null>(null);

  useEffect(() => {
    setDeck(null);
    if (!file || !accessToken) return;
    const supported = file.file_size <= 25 * 1024 * 1024 && isPreviewSupported(file.mime_type, file.filename);
    if (!supported) return;

    let revokedUrl: string | null = null;
    let active = true;

    setLoading(true);
    setError(null);
    setObjectUrl(null);
    setTextContent(null);

    downloadFileBlob(accessToken, file.file_id)
      .then(async (blob) => {
        if (!active) return;
        const category = getFileCategory(file.mime_type, file.filename);
        if (category === "presentation") {
          setDeck(blob);
        } else if (category === "text") {
          const txt = await blob.slice(0, 512 * 1024).text();
          if (active) setTextContent(txt);
        } else {
          const effectiveMime = getEffectiveMime(file.mime_type, file.filename);
          const typedBlob = new Blob([blob], { type: effectiveMime });
          revokedUrl = URL.createObjectURL(typedBlob);
          if (active) setObjectUrl(revokedUrl);
        }
      })
      .catch((err) => {
        if (active) {
          setError(
            err instanceof Error ? err.message : "Failed to load file preview.",
          );
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
      if (revokedUrl) URL.revokeObjectURL(revokedUrl);
    };
  }, [file, accessToken]);

  if (!file) return null;

  const category = getFileCategory(file.mime_type, file.filename);
  const supported = file.file_size <= 25 * 1024 * 1024 && isPreviewSupported(file.mime_type, file.filename);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`Preview ${file.filename}`}
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4 backdrop-blur-xs"
    >
      <div className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold text-slate-900">
              {file.filename}
            </h2>
            <p className="truncate text-xs text-slate-500">
              {formatBytes(file.file_size)} •{" "}
              {category === "presentation" ? "PowerPoint presentation" : getEffectiveMime(file.mime_type, file.filename)}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => onDownload(file)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <Download className="h-3.5 w-3.5" />
              Download
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close preview"
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex flex-1 items-center justify-center overflow-auto bg-slate-50 p-6">
          {!supported ? (
            <div className="max-w-sm text-center">
              <FileWarning className="mx-auto h-10 w-10 text-slate-400" />
              <h3 className="mt-3 text-sm font-semibold text-slate-900">
                {file.file_size > 25 * 1024 * 1024 ? "Preview limit is 25 MiB" : "Preview unavailable for this format"}
              </h3>
              <p className="mt-1 text-xs text-slate-500">
                Download the file to open it locally on your device.
              </p>
              <button
                type="button"
                onClick={() => onDownload(file)}
                className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700"
              >
                <Download className="h-3.5 w-3.5" />
                Download File
              </button>
            </div>
          ) : loading ? (
            <div className="flex flex-col items-center gap-2 py-12 text-slate-500">
              <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
              <span className="text-xs">
                Verifying SHA-256 checksum & streaming from replica…
              </span>
            </div>
          ) : error ? (
            <div className="max-w-sm rounded-xl border border-rose-200 bg-rose-50 p-4 text-center text-xs text-rose-800">
              {error}
            </div>
          ) : category === "presentation" && deck ? (
            <PresentationPreview key={file.file_id} data={deck} />
          ) : category === "image" && objectUrl ? (
            <img
              src={objectUrl}
              alt={file.filename}
              className="max-h-[70vh] rounded-lg object-contain shadow-sm"
            />
          ) : category === "pdf" && objectUrl ? (
            <iframe
              src={objectUrl}
              title={file.filename}
              className="h-[70vh] w-full rounded-lg border border-slate-200 bg-white"
            />
          ) : category === "video" && objectUrl ? (
            <video
              src={objectUrl}
              controls
              className="max-h-[70vh] w-full rounded-lg bg-black"
            />
          ) : category === "text" && textContent !== null ? (
            <pre className="max-h-[70vh] w-full overflow-auto rounded-xl border border-slate-200 bg-white p-4 font-mono text-xs leading-relaxed text-slate-800">
              {textContent}
            </pre>
          ) : null}
        </div>
      </div>
    </div>
  );
}
