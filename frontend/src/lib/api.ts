import type {
  ActivityItem,
  BreadcrumbItem,
  FileDetail,
  FileItem,
  FileVersionItem,
  FolderItem,
  PaginatedResponse,
  PermissionItem,
  ReplicationJobItem,
  SharedFileItem,
  StorageNodeHealth,
} from "../types/dfms";

export type DfmsRole = "admin" | "manager" | "editor" | "viewer";

export interface DfmsUser {
  user_id: string;
  username: string;
  email: string;
  role: DfmsRole;
}

export interface ManagedAccount extends DfmsUser {
  suspended_at: string | null;
}

export interface OperationsSummary {
  outbox_waiting: number;
  outbox_oldest_due_lag_seconds: number | null;
  replication_jobs_retrying: number;
  replication_jobs_dead: number;
  replication_jobs_active: number;
  corrupt_replicas: number;
  pending_uploads: number;
}

export function getOperationsSummary(accessToken: string): Promise<OperationsSummary> {
  return apiRequest("/api/admin/operations", accessToken);
}

export function listManagedAccounts(accessToken: string, search: string, offset: number): Promise<{
  items: ManagedAccount[];
  total: number;
}> {
  const params = new URLSearchParams({ q: search, offset: String(offset) });
  return apiRequest(`/api/admin/users?${params}`, accessToken);
}

export function updateManagedAccount(
  accessToken: string,
  userId: string,
  changes: { role?: Exclude<DfmsRole, "admin">; suspended?: boolean; revoke_sessions?: boolean },
): Promise<ManagedAccount> {
  return apiRequest(`/api/admin/users/${userId}`, accessToken, {
    method: "PATCH",
    body: JSON.stringify(changes),
  });
}

export interface FirebaseAuthResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: DfmsUser;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly retryAfterSeconds?: number;
  readonly uploadRepairPart?: number;

  constructor(
    status: number,
    code: string,
    message: string,
    options?: { retryAfterSeconds?: number; uploadRepairPart?: number },
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.retryAfterSeconds = options?.retryAfterSeconds;
    this.uploadRepairPart = options?.uploadRepairPart;
  }
}

function unsignedHeader(value: string | null): number | undefined {
  if (!value || !/^\d+$/.test(value)) return undefined;
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) ? parsed : undefined;
}

async function parseErrorResponse(response: Response): Promise<ApiError> {
  let retryAfterSeconds: number | undefined;
  if (response.status === 429 || response.status === 503) {
    const retryAfter = response.headers.get("Retry-After");
    retryAfterSeconds = unsignedHeader(retryAfter);
    if (retryAfter && retryAfterSeconds === undefined && /[a-z]/i.test(retryAfter)) {
      const retryAt = Date.parse(retryAfter);
      if (Number.isFinite(retryAt)) {
        retryAfterSeconds = Math.max(0, Math.ceil((retryAt - Date.now()) / 1000));
      }
    }
  }
  const options = {
    retryAfterSeconds,
    uploadRepairPart: unsignedHeader(response.headers.get("X-Upload-Repair-Part")),
  };
  try {
    const data = await response.json();
    const err = data?.error;
    if (err && typeof err.message === "string") {
      return new ApiError(
        response.status,
        typeof err.code === "string" ? err.code : "API_ERROR",
        err.message,
        options,
      );
    }
  } catch {
    // Ignore JSON parse failures and fall back to generic error.
  }
  return new ApiError(
    response.status,
    "API_ERROR",
    `Request failed with status ${response.status}.`,
    options,
  );
}

async function apiRequest<T>(
  url: string,
  accessToken: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("Authorization", `Bearer ${accessToken}`);
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(url, {
    ...options,
    credentials: "include",
    headers,
  });

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export async function exchangeFirebaseToken(
  idToken: string,
): Promise<FirebaseAuthResponse> {
  const response = await fetch("/api/auth/firebase", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id_token: idToken }),
  });
  if (!response.ok) throw await parseErrorResponse(response);
  return (await response.json()) as FirebaseAuthResponse;
}

export async function registerFirebaseAccount(
  idToken: string,
  username?: string,
): Promise<FirebaseAuthResponse> {
  const response = await fetch("/api/auth/firebase/register", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      id_token: idToken,
      ...(username && username.trim() ? { username: username.trim() } : {}),
    }),
  });
  if (!response.ok) throw await parseErrorResponse(response);
  return (await response.json()) as FirebaseAuthResponse;
}

export async function refreshSession(): Promise<string> {
  const response = await fetch("/api/auth/refresh", { method: "POST", credentials: "include" });
  if (!response.ok) throw await parseErrorResponse(response);
  return (await response.json()).access_token;
}

export async function fetchCurrentUser(accessToken: string): Promise<DfmsUser> {
  return apiRequest<DfmsUser>("/api/auth/me", accessToken);
}

export async function logoutDfms(accessToken: string | null): Promise<void> {
  if (!accessToken) return;
  try {
    await fetch("/api/auth/logout", {
      method: "POST",
      credentials: "include",
      headers: { Authorization: `Bearer ${accessToken}` },
    });
  } catch {
    // Best-effort server revocation during sign-out.
  }
}

export interface ListFilesParams {
  limit?: number;
  offset?: number;
  q?: string;
  owner_id?: string;
  folder_id?: string | null;
  root_only?: boolean;
  mime_prefix?: string;
  sort_by?: "created_at" | "updated_at" | "filename" | "file_size";
  sort_dir?: "asc" | "desc";
}

export async function listFiles(
  accessToken: string,
  params: ListFilesParams = {},
): Promise<PaginatedResponse<FileItem>> {
  const sp = new URLSearchParams();
  if (params.limit != null) sp.set("limit", String(params.limit));
  if (params.offset != null) sp.set("offset", String(params.offset));
  if (params.q) sp.set("q", params.q);
  if (params.owner_id) sp.set("owner_id", params.owner_id);
  if (params.folder_id) sp.set("folder_id", params.folder_id);
  if (params.root_only) sp.set("root_only", "true");
  if (params.mime_prefix) sp.set("mime_prefix", params.mime_prefix);
  if (params.sort_by) sp.set("sort_by", params.sort_by);
  if (params.sort_dir) sp.set("sort_dir", params.sort_dir);
  const qs = sp.toString();
  return apiRequest<PaginatedResponse<FileItem>>(
    `/api/files${qs ? `?${qs}` : ""}`,
    accessToken,
  );
}

export async function getFileDetail(
  accessToken: string,
  fileId: string,
): Promise<FileDetail> {
  return apiRequest<FileDetail>(`/api/files/${fileId}`, accessToken);
}

export async function listFileVersions(
  accessToken: string,
  fileId: string,
): Promise<{ file_id: string; items: FileVersionItem[] }> {
  return apiRequest<{ file_id: string; items: FileVersionItem[] }>(
    `/api/files/${fileId}/versions`,
    accessToken,
  );
}

interface UploadSessionInfo {
  upload_id: string;
  state: string;
  part_size: number;
  next_part: number;
}

export async function uploadFileWithProgress(
  accessToken: string,
  file: File,
  uploadId: string,
  options: {
    folderId?: string | null;
    versionTarget?: { fileId: string; expectedVersion: number };
    onProgress?: (percent: number) => void;
    signal?: AbortSignal;
  },
): Promise<FileItem> {
  const { signal, versionTarget } = options;
  const session = await apiRequest<UploadSessionInfo>("/api/uploads", accessToken, {
    method: "POST",
    signal,
    body: JSON.stringify({
      upload_id: uploadId,
      filename: file.name,
      size_bytes: file.size,
      mime_type: file.type || "application/octet-stream",
      folder_id: options.folderId,
      target_file_id: versionTarget?.fileId,
      expected_version: versionTarget?.expectedVersion,
    }),
  });
  const { part_size: partSize } = session;
  async function sendPart(index: number) {
    const end = Math.min(file.size, (index + 1) * partSize);
    const body = new FormData();
    body.append("part", file.slice(index * partSize, end), "part");
    await apiRequest<UploadSessionInfo>(`/api/uploads/${uploadId}/parts/${index}`, accessToken, {
      method: "PUT",
      body,
      signal,
    });
    options.onProgress?.(Math.min(99, Math.round((end / file.size) * 100)));
  }
  if (session.state === "PENDING") {
    for (let index = session.next_part; index * partSize < file.size; index += 1) {
      await sendPart(index);
    }
  }
  const complete = () => apiRequest<FileItem>(`/api/uploads/${uploadId}/complete`, accessToken, {
    method: "POST",
    signal,
  });
  try {
    return await complete();
  } catch (error) {
    if (
      !(error instanceof ApiError) || error.code !== "UPLOAD_PART_REPAIR_REQUIRED" ||
      error.uploadRepairPart === undefined || error.uploadRepairPart * partSize >= file.size
    ) {
      throw error;
    }
    await sendPart(error.uploadRepairPart);
    return complete();
  }
}

export function cancelUpload(accessToken: string, uploadId: string): Promise<void> {
  return apiRequest(`/api/uploads/${uploadId}`, accessToken, { method: "DELETE" });
}

export function restoreFileVersion(
  accessToken: string, fileId: string, version: number, expectedVersion: number,
): Promise<FileItem> {
  return apiRequest(`/api/files/${fileId}/versions/${version}/restore`, accessToken, {
    method: "POST",
    body: JSON.stringify({ expected_version: expectedVersion }),
  });
}

export async function downloadFileBlob(
  accessToken: string,
  fileId: string,
  version?: number,
): Promise<Blob> {
  const versionQuery = version === undefined ? "" : `?version_number=${version}`;
  const response = await fetch(`/api/files/${fileId}/download${versionQuery}`, {
    method: "GET",
    credentials: "include",
    headers: { Authorization: `Bearer ${accessToken}` },
  });
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return await response.blob();
}

export async function updateFile(
  accessToken: string,
  fileId: string,
  payload: { expected_revision?: number; filename?: string; folder_id?: string | null; move_to_root?: boolean },
): Promise<FileItem> {
  return apiRequest<FileItem>(`/api/files/${fileId}`, accessToken, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function starFile(accessToken: string, fileId: string): Promise<void> {
  await apiRequest(`/api/files/${fileId}/star`, accessToken, { method: "POST" });
}

export async function unstarFile(accessToken: string, fileId: string): Promise<void> {
  await apiRequest(`/api/files/${fileId}/star`, accessToken, { method: "DELETE" });
}

export async function listStarredFiles(
  accessToken: string,
): Promise<PaginatedResponse<FileItem>> {
  return apiRequest<PaginatedResponse<FileItem>>("/api/files/starred", accessToken);
}

export async function listSharedWithMe(
  accessToken: string,
): Promise<PaginatedResponse<SharedFileItem>> {
  return apiRequest<PaginatedResponse<SharedFileItem>>(
    "/api/files/shared-with-me",
    accessToken,
  );
}

export async function listTrashFiles(
  accessToken: string,
): Promise<PaginatedResponse<FileItem>> {
  return apiRequest<PaginatedResponse<FileItem>>("/api/files/trash", accessToken);
}

export async function moveToTrash(accessToken: string, fileId: string): Promise<void> {
  await apiRequest(`/api/files/${fileId}/trash`, accessToken, { method: "POST" });
}

export async function restoreFile(accessToken: string, fileId: string): Promise<FileItem> {
  return apiRequest<FileItem>(`/api/files/${fileId}/restore`, accessToken, {
    method: "POST",
  });
}

export async function permanentDeleteFile(
  accessToken: string,
  fileId: string,
): Promise<void> {
  await apiRequest(`/api/files/${fileId}/permanent`, accessToken, {
    method: "DELETE",
  });
}

export async function listFolders(
  accessToken: string,
  parentId?: string | null,
  includeAll = false,
): Promise<{ items: FolderItem[]; breadcrumbs: BreadcrumbItem[] }> {
  const sp = new URLSearchParams();
  if (parentId) sp.set("parent_id", parentId);
  if (includeAll) sp.set("include_all", "true");
  const qs = sp.toString();
  return apiRequest<{ items: FolderItem[]; breadcrumbs: BreadcrumbItem[] }>(
    `/api/folders${qs ? `?${qs}` : ""}`,
    accessToken,
  );
}

export async function createFolder(
  accessToken: string,
  name: string,
  parentId?: string | null,
): Promise<FolderItem> {
  return apiRequest<FolderItem>("/api/folders", accessToken, {
    method: "POST",
    body: JSON.stringify({ name, parent_id: parentId ?? null }),
  });
}

export async function updateFolder(
  accessToken: string,
  folderId: string,
  payload: { name?: string; parent_id?: string | null; move_to_root?: boolean },
): Promise<FolderItem> {
  return apiRequest<FolderItem>(`/api/folders/${folderId}`, accessToken, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteFolder(accessToken: string, folderId: string): Promise<void> {
  await apiRequest(`/api/folders/${folderId}`, accessToken, { method: "DELETE" });
}

export async function listFilePermissions(
  accessToken: string,
  fileId: string,
): Promise<{ file_id: string; items: PermissionItem[] }> {
  return apiRequest<{ file_id: string; items: PermissionItem[] }>(
    `/api/files/${fileId}/permissions`,
    accessToken,
  );
}

export async function shareFile(
  accessToken: string,
  fileId: string,
  payload: { email: string; role: "viewer" | "editor"; expires_at?: string | null },
): Promise<PermissionItem> {
  return apiRequest<PermissionItem>(`/api/files/${fileId}/permissions`, accessToken, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function revokeFilePermission(
  accessToken: string,
  fileId: string,
  targetUserId: string,
): Promise<void> {
  await apiRequest(`/api/files/${fileId}/permissions/${targetUserId}`, accessToken, {
    method: "DELETE",
  });
}

export async function listActivity(
  accessToken: string,
  params: { limit?: number; offset?: number; action?: string; scope?: "mine" | "all" } = {},
): Promise<PaginatedResponse<ActivityItem>> {
  const sp = new URLSearchParams();
  if (params.limit != null) sp.set("limit", String(params.limit));
  if (params.offset != null) sp.set("offset", String(params.offset));
  if (params.action) sp.set("action", params.action);
  if (params.scope) sp.set("scope", params.scope);
  const qs = sp.toString();
  return apiRequest<PaginatedResponse<ActivityItem>>(
    `/api/activity${qs ? `?${qs}` : ""}`,
    accessToken,
  );
}

export async function listNodeHealth(
  accessToken: string,
): Promise<{ storage_nodes: StorageNodeHealth[] }> {
  return apiRequest<{ storage_nodes: StorageNodeHealth[] }>(
    "/api/nodes/health",
    accessToken,
  );
}

export async function listReplicationJobs(
  accessToken: string,
  statusFilter?: string,
): Promise<{ items: ReplicationJobItem[] }> {
  const qs = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : "";
  return apiRequest<{ items: ReplicationJobItem[] }>(
    `/api/nodes/replication-jobs${qs}`,
    accessToken,
  );
}

export async function retryReplicationJob(
  accessToken: string,
  jobId: string,
): Promise<void> {
  await apiRequest(`/api/nodes/replication-jobs/${jobId}/retry`, accessToken, {
    method: "POST",
  });
}

export async function registerStorageNode(
  accessToken: string,
  payload: { node_name: string; node_address: string; capacity_bytes?: number | null },
): Promise<void> {
  await apiRequest("/api/nodes", accessToken, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function checkBackendReadiness(): Promise<{ status: string; service: string }> {
  const response = await fetch("/api/health/ready");
  if (!response.ok) throw await parseErrorResponse(response);
  return (await response.json()) as { status: string; service: string };
}

export interface IntegrityIssue {
  file_id: string;
  filename: string;
  version_number: number;
  verified: number;
  damaged: number;
  required: number;
  in_trash: boolean;
}

export function listIntegrityIssues(token: string, offset: number) {
  return apiRequest<IntegrityIssue[]>(`/api/admin/integrity?offset=${offset}&limit=11`, token);
}

export interface AdmissionSnapshot {
  scope: "process";
  decisions: { policy: string; outcome: string; count: number }[];
  transfer_slots: { transfer: string; active: number; limit: number }[];
}

export function getAdmissionSnapshot(token: string): Promise<AdmissionSnapshot> {
  return apiRequest("/api/admin/admission", token);
}
