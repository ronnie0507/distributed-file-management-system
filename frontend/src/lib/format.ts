export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || Number.isNaN(bytes)) return "—";
  if (bytes === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const idx = Math.min(
    Math.floor(Math.log(bytes) / Math.log(1024)),
    units.length - 1,
  );
  const val = bytes / 1024 ** idx;
  return `${val >= 10 || idx === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[idx]}`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatRelativeDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  const diffMs = Date.now() - date.getTime();
  const mins = Math.floor(diffMs / 60000);
  if (mins < 1) return "Just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d ago`;
  return date.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export type FileCategory =
  | "image"
  | "presentation"
  | "pdf"
  | "text"
  | "video"
  | "audio"
  | "archive"
  | "other";

export function inferMimeFromFilename(filename: string): string | null {
  const ext = filename.split(".").pop()?.toLowerCase() ?? "";
  const map: Record<string, string> = {
    png: "image/png",
    jpg: "image/jpeg",
    jpeg: "image/jpeg",
    gif: "image/gif",
    webp: "image/webp",
    svg: "image/svg+xml",
    pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    pdf: "application/pdf",
    txt: "text/plain",
    md: "text/markdown",
    csv: "text/csv",
    json: "application/json",
    log: "text/plain",
    yaml: "text/yaml",
    yml: "text/yaml",
    xml: "application/xml",
    ts: "text/plain",
    tsx: "text/plain",
    js: "text/plain",
    py: "text/plain",
    mp4: "video/mp4",
    webm: "video/webm",
    mp3: "audio/mpeg",
    wav: "audio/wav",
    zip: "application/zip",
  };
  return map[ext] ?? null;
}

export function getEffectiveMime(
  mimeType: string | null | undefined,
  filename: string,
): string {
  if (mimeType && mimeType !== "application/octet-stream") {
    return mimeType;
  }
  return inferMimeFromFilename(filename) ?? mimeType ?? "application/octet-stream";
}

export function getFileCategory(
  mimeType: string | null | undefined,
  filename: string,
): FileCategory {
  const mime = getEffectiveMime(mimeType, filename).toLowerCase();
  if (/\.pptx$/i.test(filename) || mime === "application/vnd.openxmlformats-officedocument.presentationml.presentation") return "presentation";
  if (mime.startsWith("image/")) return "image";
  if (mime === "application/pdf") return "pdf";
  if (
    mime.startsWith("text/") ||
    mime === "application/json" ||
    mime === "application/xml"
  ) {
    return "text";
  }
  if (mime.startsWith("video/")) return "video";
  if (mime.startsWith("audio/")) return "audio";
  if (
    mime.includes("zip") ||
    mime.includes("tar") ||
    mime.includes("gzip")
  ) {
    return "archive";
  }
  return "other";
}

export function isPreviewSupported(
  mimeType: string | null | undefined,
  filename: string,
): boolean {
  const cat = getFileCategory(mimeType, filename);
  return cat === "presentation" || cat === "image" || cat === "pdf" || cat === "text" || cat === "video";
}
