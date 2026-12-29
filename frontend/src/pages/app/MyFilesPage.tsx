import { useSearchParams } from "react-router-dom";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ChevronRight,
  Download,
  Eye,
  File as FileIcon,
  Folder,
  FolderInput,
  FolderPlus,
  Grid,
  Info,
  List,
  Loader2,
  Pencil,
  Search,
  Share2,
  Star,
  Trash2,
  FilePlus2,
} from "lucide-react";
import { AppShell } from "../../components/workspace/AppShell";
import { FileDetailsDrawer } from "../../components/workspace/FileDetailsDrawer";
import { FilePreviewModal } from "../../components/workspace/FilePreviewModal";
import { ShareModal } from "../../components/workspace/ShareModal";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { useUploads } from "../../context/UploadContext";
import {
  createFolder,
  deleteFolder,
  downloadFileBlob,
  listFiles,
  listFolders,
  moveToTrash,
  starFile,
  unstarFile,
  updateFile,
} from "../../lib/api";
import { formatBytes, formatRelativeDate } from "../../lib/format";
import type { BreadcrumbItem, FileItem, FolderItem } from "../../types/dfms";

export function MyFilesPage() {
  const { accessToken, user } = useAuth();
  const { pushToast } = useToast();
  const { enqueueUploads, uploadRevision } = useUploads();

  const [params, setParams] = useSearchParams();
  const currentFolderId = params.get("folder");
  const foldersOnly = !currentFolderId && params.get("view") === "folders";
  const filesOnly = !currentFolderId && params.get("view") === "files";
  function setCurrentFolderId(id: string | null) {
    setSearch("");
    setSelectedIds(new Set());
    setParams(id ? { folder: id } : {});
  }
  const [breadcrumbs, setBreadcrumbs] = useState<BreadcrumbItem[]>([]);
  const [folders, setFolders] = useState<FolderItem[]>([]);
  const [allFolders, setAllFolders] = useState<FolderItem[]>([]);
  const [files, setFiles] = useState<FileItem[]>([]);
  const [loading, setLoading] = useState(true);

  const [viewMode, setViewMode] = useState<"list" | "grid">("list");
  const [search, setSearch] = useState("");
  const [mimePrefix, setMimePrefix] = useState("");
  const [sortBy, setSortBy] = useState<
    "created_at" | "updated_at" | "filename" | "file_size"
  >("created_at");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");

  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [previewFile, setPreviewFile] = useState<FileItem | null>(null);
  const [detailFileId, setDetailFileId] = useState<string | null>(null);
  const [shareTarget, setShareTarget] = useState<FileItem | null>(null);

  const [newFolderOpen, setNewFolderOpen] = useState(false);
  const [newFolderName, setNewFolderName] = useState("");
  const [renameTarget, setRenameTarget] = useState<FileItem | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [moveTargets, setMoveTargets] = useState<string[]>([]);
  const [moveDestId, setMoveDestId] = useState<string>("__root__");

  const refresh = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    try {
      if (foldersOnly) {
        const result = await listFolders(accessToken, null, true);
        setFolders(result.items.filter(folder => folder.name.toLowerCase().includes(search.trim().toLowerCase())));
        setAllFolders(result.items);
        setBreadcrumbs([]);
        setFiles([]);
        return;
      }
      const [folderRes, allFolderRes, fileRes] = await Promise.all([
        listFolders(accessToken, currentFolderId),
        listFolders(accessToken, null, true),
        listFiles(accessToken, {
          limit: 100,
          owner_id: user?.user_id,
          folder_id: currentFolderId,
          root_only: !filesOnly && currentFolderId === null && !search.trim(),
          q: search.trim() || undefined,
          mime_prefix: mimePrefix || undefined,
          sort_by: sortBy,
          sort_dir: sortDir,
        }),
      ]);
      setFolders(filesOnly || search.trim() ? [] : folderRes.items);
      setBreadcrumbs(folderRes.breadcrumbs);
      setAllFolders(allFolderRes.items);
      setFiles(fileRes.items);
    } catch (err) {
      pushToast(
        "error",
        err instanceof Error ? err.message : "Failed to load files.",
      );
    } finally {
      setLoading(false);
    }
  }, [
    accessToken,
    currentFolderId,
    filesOnly,
    foldersOnly,
    user?.user_id,
    search,
    mimePrefix,
    sortBy,
    sortDir,
    pushToast,
  ]);

  useEffect(() => {
    void refresh();
  }, [refresh, uploadRevision]);

  const handleDownload = async (file: FileItem) => {
    if (!accessToken) return;
    try {
      const blob = await downloadFileBlob(accessToken, file.file_id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = file.filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      pushToast(
        "error",
        err instanceof Error ? err.message : "Download failed.",
      );
    }
  };

  const handleToggleStar = async (file: FileItem) => {
    if (!accessToken) return;
    try {
      if (file.is_starred) {
        await unstarFile(accessToken, file.file_id);
      } else {
        await starFile(accessToken, file.file_id);
      }
      setFiles((prev) =>
        prev.map((f) =>
          f.file_id === file.file_id ? { ...f, is_starred: !f.is_starred } : f,
        ),
      );
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "Failed to update star.");
    }
  };

  const handleTrash = async (ids: string[]) => {
    if (!accessToken || ids.length === 0) return;
    try {
      await Promise.all(ids.map((id) => moveToTrash(accessToken, id)));
      setSelectedIds(new Set());
      pushToast("info", `Moved ${ids.length} item(s) to Trash.`);
      void refresh();
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "Delete failed.");
    }
  };

  const handleCreateFolder = async (e: FormEvent) => {
    e.preventDefault();
    if (!accessToken || !newFolderName.trim()) return;
    try {
      await createFolder(accessToken, newFolderName.trim(), currentFolderId);
      setNewFolderName("");
      setNewFolderOpen(false);
      pushToast("success", "Folder created.");
      void refresh();
    } catch (err) {
      pushToast(
        "error",
        err instanceof Error ? err.message : "Failed to create folder.",
      );
    }
  };

  const handleRenameSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!accessToken || !renameTarget || !renameValue.trim()) return;
    try {
      await updateFile(accessToken, renameTarget.file_id, {
        filename: renameValue.trim(),
        expected_revision: renameTarget.revision,
      });
      setRenameTarget(null);
      pushToast("success", "File renamed.");
      void refresh();
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "Rename failed.");
    }
  };

  const handleMoveSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!accessToken || moveTargets.length === 0) return;
    try {
      await Promise.all(
        moveTargets.map((id) =>
          updateFile(
            accessToken,
            id,
            {
              expected_revision: files.find((file) => file.file_id === id)?.revision,
              ...(moveDestId === "__root__" ? { move_to_root: true } : { folder_id: moveDestId }),
            },
          ),
        ),
      );
      setMoveTargets([]);
      setSelectedIds(new Set());
      pushToast("success", "Moved selected file(s).");
      void refresh();
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "Move failed.");
    }
  };

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const allSelected = files.length > 0 && selectedIds.size === files.length;

  return (
    <AppShell
      title={foldersOnly ? "All Folders" : filesOnly ? "All Files" : "My Files"}
      subtitle="Browse, organize, preview, and share your distributed files."
      actions={
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setNewFolderOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <FolderPlus className="h-3.5 w-3.5" />
            <span className="sr-only sm:not-sr-only">New Folder</span>
          </button>
          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50">
            <FilePlus2 className="h-3.5 w-3.5" />
            <span className="sr-only sm:not-sr-only">Quick Add</span>
            <input
              type="file"
              multiple
              className="sr-only"
              onChange={(e) => {
                const list = Array.from(e.target.files ?? []);
                if (list.length > 0) enqueueUploads(list, currentFolderId);
                e.target.value = "";
              }}
            />
          </label>
        </div>
      }
    >
      <div className="space-y-4">
        {/* Breadcrumbs & Toolbar */}
        <div className="flex flex-col justify-between gap-3 rounded-2xl border border-slate-200/80 bg-white p-4 shadow-xs lg:flex-row lg:items-center">
          <nav aria-label="Folder breadcrumbs" className="flex flex-wrap items-center gap-1 text-xs">
            <button
              type="button"
              onClick={() => {
                setCurrentFolderId(null);
                setSelectedIds(new Set());
              }}
              className={`rounded px-2 py-1 font-medium ${
                currentFolderId === null
                  ? "bg-indigo-50 text-indigo-700"
                  : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              My Files
            </button>
            {breadcrumbs.map((b) => (
              <span key={b.folder_id} className="flex items-center gap-1">
                <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
                <button
                  type="button"
                  onClick={() => {
                    setCurrentFolderId(b.folder_id);
                    setSelectedIds(new Set());
                  }}
                  className={`rounded px-2 py-1 font-medium ${
                    currentFolderId === b.folder_id
                      ? "bg-indigo-50 text-indigo-700"
                      : "text-slate-600 hover:bg-slate-100"
                  }`}
                >
                  {b.name}
                </button>
              </span>
            ))}
          </nav>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute top-2.5 left-2.5 h-3.5 w-3.5 text-slate-400" />
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={foldersOnly ? "Search folders…" : "Search files…"}
                className="w-44 rounded-lg border border-slate-200 py-1.5 pr-3 pl-8 text-xs text-slate-800 outline-none focus:border-indigo-500 sm:w-56"
              />
            </div>

            {!foldersOnly && <>
            <select
              aria-label="Filter by type"
              value={mimePrefix}
              onChange={(e) => setMimePrefix(e.target.value)}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 outline-none"
            >
              <option value="">All types</option>
              <option value="image/">Images</option>
              <option value="application/pdf">PDFs</option>
              <option value="text/">Text</option>
              <option value="video/">Videos</option>
            </select>

            <select
              aria-label="Sort files"
              value={`${sortBy}:${sortDir}`}
              onChange={(e) => {
                const [col, dir] = e.target.value.split(":");
                setSortBy(col as typeof sortBy);
                setSortDir(dir as typeof sortDir);
              }}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 outline-none"
            >
              <option value="created_at:desc">Newest first</option>
              <option value="created_at:asc">Oldest first</option>
              <option value="filename:asc">Name A–Z</option>
              <option value="file_size:desc">Largest first</option>
            </select>
            </>}

            <div className="flex rounded-lg border border-slate-200 p-0.5">
              <button
                type="button"
                aria-label="List view"
                onClick={() => setViewMode("list")}
                className={`rounded p-1.5 ${
                  viewMode === "list"
                    ? "bg-slate-100 text-slate-900"
                    : "text-slate-400"
                }`}
              >
                <List className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                aria-label="Grid view"
                onClick={() => setViewMode("grid")}
                className={`rounded p-1.5 ${
                  viewMode === "grid"
                    ? "bg-slate-100 text-slate-900"
                    : "text-slate-400"
                }`}
              >
                <Grid className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        </div>

        {/* Bulk Selection Bar */}
        {selectedIds.size > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-2.5 text-xs text-indigo-900">
            <span className="font-semibold">{selectedIds.size} selected</span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setMoveTargets(Array.from(selectedIds))}
                className="inline-flex items-center gap-1 rounded-lg bg-white px-3 py-1.5 font-medium text-slate-700 shadow-xs hover:bg-slate-50"
              >
                <FolderInput className="h-3.5 w-3.5" /> Move
              </button>
              <button
                type="button"
                onClick={() => void handleTrash(Array.from(selectedIds))}
                className="inline-flex items-center gap-1 rounded-lg bg-rose-600 px-3 py-1.5 font-medium text-white hover:bg-rose-700"
              >
                <Trash2 className="h-3.5 w-3.5" /> Move to Trash
              </button>
              <button
                type="button"
                onClick={() => setSelectedIds(new Set())}
                className="px-2 py-1 font-medium text-indigo-700 hover:underline"
              >
                Clear
              </button>
            </div>
          </div>
        )}

        {/* Content */}
        {loading ? (
          <div className="flex justify-center py-16">
            <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
          </div>
        ) : folders.length === 0 && files.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-12 text-center">
            <Folder className="mx-auto h-10 w-10 text-slate-300" />
            <h3 className="mt-3 text-sm font-semibold text-slate-900">
              This location is empty
            </h3>
            <p className="mt-1 text-xs text-slate-500">
              {search.trim() ? "Try a different search." : foldersOnly ? "Create a folder to get started." : "Upload files to get started."}
            </p>
          </div>
        ) : viewMode === "grid" ? (
          <div className="grid gap-4 sm:grid-cols-2 md:grid-cols-3 xl:grid-cols-4">
            {folders.map((folder) => (
              <div
                key={folder.folder_id}
                onDoubleClick={() => setCurrentFolderId(folder.folder_id)}
                className="group flex cursor-pointer items-center justify-between rounded-2xl border border-slate-200 bg-white p-4 shadow-xs transition-shadow hover:shadow-md"
              >
                <button
                  type="button"
                  onClick={() => setCurrentFolderId(folder.folder_id)}
                  className="flex min-w-0 flex-1 items-center gap-3 text-left"
                >
                  <Folder className="h-5 w-5 shrink-0 text-amber-500" />
                  <span className="truncate text-xs font-semibold text-slate-800">
                    {folder.name}
                  </span>
                </button>
                <button
                  type="button"
                  aria-label={`Delete folder ${folder.name}`}
                  onClick={async () => {
                    if (!accessToken) return;
                    await deleteFolder(accessToken, folder.folder_id);
                    pushToast("info", `Removed folder "${folder.name}"`);
                    void refresh();
                  }}
                  className="rounded p-1 text-slate-400 opacity-0 group-hover:opacity-100 hover:bg-rose-50 hover:text-rose-600"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
            {files.map((file) => (
              <div
                key={file.file_id}
                className={`flex flex-col justify-between rounded-2xl border bg-white p-4 shadow-xs ${
                  selectedIds.has(file.file_id)
                    ? "border-indigo-500 ring-2 ring-indigo-100"
                    : "border-slate-200"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <input
                    type="checkbox"
                    checked={selectedIds.has(file.file_id)}
                    onChange={() => toggleSelect(file.file_id)}
                    aria-label={`Select ${file.filename}`}
                    className="mt-0.5 rounded border-slate-300"
                  />
                  <button
                    type="button"
                    onClick={() => void handleToggleStar(file)}
                    aria-label={file.is_starred ? "Unstar" : "Star"}
                    className="text-slate-400 hover:text-amber-500"
                  >
                    <Star
                      className={`h-4 w-4 ${
                        file.is_starred ? "fill-amber-400 text-amber-400" : ""
                      }`}
                    />
                  </button>
                </div>
                <button
                  type="button"
                  onClick={() => setPreviewFile(file)}
                  className="my-3 text-left"
                >
                  <FileIcon className="h-7 w-7 text-indigo-600" />
                  <p className="mt-2 truncate text-xs font-semibold text-slate-900">
                    {file.filename}
                  </p>
                  <p className="text-[11px] text-slate-500">
                    {formatBytes(file.file_size)}
                  </p>
                </button>
                <div className="flex items-center justify-between border-t border-slate-100 pt-2 text-slate-400">
                  <button
                    type="button"
                    onClick={() => setPreviewFile(file)}
                    title="Preview"
                    className="rounded p-1 hover:bg-slate-100 hover:text-slate-700"
                  >
                    <Eye className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDownload(file)}
                    title="Download"
                    className="rounded p-1 hover:bg-slate-100 hover:text-slate-700"
                  >
                    <Download className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => setShareTarget(file)}
                    title="Share"
                    className="rounded p-1 hover:bg-slate-100 hover:text-slate-700"
                  >
                    <Share2 className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => setDetailFileId(file.file_id)}
                    title="Details"
                    className="rounded p-1 hover:bg-slate-100 hover:text-slate-700"
                  >
                    <Info className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="overflow-x-auto rounded-2xl border border-slate-200/80 bg-white shadow-xs">
            <table className="file-list w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50/80 text-[11px] font-semibold text-slate-500">
                <tr>
                  <th className="w-10 px-4 py-3">
                    <input
                      type="checkbox"
                      checked={allSelected}
                      onChange={() =>
                        setSelectedIds(
                          allSelected
                            ? new Set()
                            : new Set(files.map((f) => f.file_id)),
                        )
                      }
                      aria-label="Select all files"
                    />
                  </th>
                  <th className="px-4 py-3">Name</th>
                  <th className="px-4 py-3">Size</th>
                  <th className="hidden px-4 py-3 sm:table-cell">Availability</th>
                  <th className="hidden px-4 py-3 md:table-cell">Modified</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {folders.map((folder) => (
                  <tr key={folder.folder_id} className="hover:bg-slate-50/80">
                    <td className="px-4 py-3" />
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        onClick={() => setCurrentFolderId(folder.folder_id)}
                        className="flex items-center gap-2.5 font-semibold text-slate-800 hover:text-indigo-600"
                      >
                        <Folder className="h-4 w-4 text-amber-500" />
                        <span>{folder.name}</span>
                      </button>
                    </td>
                    <td className="px-4 py-3 text-slate-400">—</td>
                    <td className="hidden px-4 py-3 text-slate-400 sm:table-cell">
                      Folder
                    </td>
                    <td className="hidden px-4 py-3 text-slate-500 md:table-cell">
                      {formatRelativeDate(folder.updated_at)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button
                        type="button"
                        onClick={async () => {
                          if (!accessToken) return;
                          await deleteFolder(accessToken, folder.folder_id);
                          pushToast("info", `Removed folder "${folder.name}"`);
                          void refresh();
                        }}
                        className="rounded p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                        title="Delete folder"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
                {files.map((file) => (
                  <tr key={file.file_id} className="hover:bg-slate-50/80">
                    <td className="px-4 py-3">
                      <input
                        type="checkbox"
                        checked={selectedIds.has(file.file_id)}
                        onChange={() => toggleSelect(file.file_id)}
                        aria-label={`Select ${file.filename}`}
                      />
                    </td>
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        onClick={() => setPreviewFile(file)}
                        className="flex items-center gap-2.5 font-medium text-slate-900 hover:text-indigo-600"
                      >
                        <FileIcon className="h-4 w-4 shrink-0 text-indigo-600" />
                        <span className="max-w-[220px] truncate">
                          {file.filename}
                        </span>
                      </button>
                    </td>
                    <td className="px-4 py-3 text-slate-600">
                      {formatBytes(file.file_size)}
                    </td>
                    <td className="hidden px-4 py-3 sm:table-cell">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                          file.availability_state === "AVAILABLE"
                            ? "bg-emerald-50 text-emerald-700"
                            : "bg-amber-50 text-amber-700"
                        }`}
                      >
                        {file.availability_state}
                      </span>
                    </td>
                    <td className="hidden px-4 py-3 text-slate-500 md:table-cell">
                      {formatRelativeDate(file.updated_at)}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center justify-end gap-1 text-slate-400">
                        <button
                          type="button"
                          onClick={() => void handleToggleStar(file)}
                          title={file.is_starred ? "Unstar" : "Star"}
                          className="rounded p-1.5 hover:bg-slate-100 hover:text-amber-500"
                        >
                          <Star
                            className={`h-3.5 w-3.5 ${
                              file.is_starred ? "fill-amber-400 text-amber-400" : ""
                            }`}
                          />
                        </button>
                        <button
                          type="button"
                          onClick={() => setPreviewFile(file)}
                          title="Preview"
                          className="rounded p-1.5 hover:bg-slate-100 hover:text-slate-700"
                        >
                          <Eye className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleDownload(file)}
                          title="Download"
                          className="rounded p-1.5 hover:bg-slate-100 hover:text-slate-700"
                        >
                          <Download className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setRenameTarget(file);
                            setRenameValue(file.filename);
                          }}
                          title="Rename"
                          className="rounded p-1.5 hover:bg-slate-100 hover:text-slate-700"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => setShareTarget(file)}
                          title="Share"
                          className="rounded p-1.5 hover:bg-slate-100 hover:text-slate-700"
                        >
                          <Share2 className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => setDetailFileId(file.file_id)}
                          title="Details"
                          className="rounded p-1.5 hover:bg-slate-100 hover:text-slate-700"
                        >
                          <Info className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleTrash([file.file_id])}
                          title="Move to Trash"
                          className="rounded p-1.5 hover:bg-rose-50 hover:text-rose-600"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Create Folder Modal */}
      {newFolderOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form
            onSubmit={handleCreateFolder}
            className="w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-6 shadow-xl"
          >
            <h2 className="text-sm font-semibold text-slate-900">New Folder</h2>
            <input
              type="text"
              autoFocus
              required
              placeholder="Folder name"
              value={newFolderName}
              onChange={(e) => setNewFolderName(e.target.value)}
              className="mt-3 w-full rounded-lg border border-slate-200 px-3 py-2 text-xs outline-none focus:border-indigo-500"
            />
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setNewFolderOpen(false)}
                className="rounded-lg px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
              >
                Create
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Rename Modal */}
      {renameTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form
            onSubmit={handleRenameSubmit}
            className="w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-6 shadow-xl"
          >
            <h2 className="text-sm font-semibold text-slate-900">Rename File</h2>
            <input
              type="text"
              autoFocus
              required
              value={renameValue}
              onChange={(e) => setRenameValue(e.target.value)}
              className="mt-3 w-full rounded-lg border border-slate-200 px-3 py-2 text-xs outline-none focus:border-indigo-500"
            />
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setRenameTarget(null)}
                className="rounded-lg px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
              >
                Save
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Move Modal */}
      {moveTargets.length > 0 && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form
            onSubmit={handleMoveSubmit}
            className="w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-6 shadow-xl"
          >
            <h2 className="text-sm font-semibold text-slate-900">
              Move {moveTargets.length} file(s)
            </h2>
            <select
              value={moveDestId}
              onChange={(e) => setMoveDestId(e.target.value)}
              className="mt-3 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs outline-none focus:border-indigo-500"
            >
              <option value="__root__">My Files (Root)</option>
              {allFolders.map((f) => (
                <option key={f.folder_id} value={f.folder_id}>
                  {f.name}
                </option>
              ))}
            </select>
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setMoveTargets([])}
                className="rounded-lg px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
              >
                Move Here
              </button>
            </div>
          </form>
        </div>
      )}

      <FilePreviewModal
        file={previewFile}
        onClose={() => setPreviewFile(null)}
        onDownload={handleDownload}
      />
      <FileDetailsDrawer
        onRestored={() => void refresh()}
        fileId={detailFileId}
        onClose={() => setDetailFileId(null)}
      />
      <ShareModal file={shareTarget} onClose={() => setShareTarget(null)} />
    </AppShell>
  );
}
