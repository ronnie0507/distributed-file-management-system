export interface FileItem {
  file_id: string;
  folder_id: string | null;
  filename: string;
  checksum: string;
  file_size: number;
  mime_type: string | null;
  current_version: number;
  revision: number;
  upload_state: string;
  availability_state: string;
  replication_factor: number;
  created_at: string | null;
  updated_at: string | null;
  deleted_at: string | null;
  is_starred: boolean;
  owner_id?: string;
  owner_username?: string | null;
  owner_email?: string | null;
}

export interface ReplicaInfo {
  replica_id: string;
  node_name: string;
  status: string;
  checksum_verified_at: string | null;
}

export interface FileDetail extends FileItem {
  can_edit: boolean;
  duplicate_count: number;
  owner_id: string;
  owner_username: string | null;
  owner_email: string | null;
  replicas: ReplicaInfo[];
}

export interface FileVersionItem {
  version_id: string;
  version_number: number;
  checksum: string;
  file_size: number;
  created_at: string;
}

export interface SharedFileItem extends FileItem {
  owner_id: string;
  owner_username: string;
  owner_email: string;
  permission_role: "viewer" | "editor";
  shared_at: string;
  expires_at: string | null;
}

export interface FolderItem {
  folder_id: string;
  owner_id: string;
  parent_id: string | null;
  name: string;
  created_at: string;
  updated_at: string;
}

export interface BreadcrumbItem {
  folder_id: string;
  name: string;
}

export interface PermissionItem {
  permission_id: string;
  user_id: string;
  username: string;
  email: string;
  role: "viewer" | "editor";
  expires_at: string | null;
  created_at: string;
}

export interface ActivityItem {
  audit_id: string;
  action: string;
  resource_type: string;
  resource_id: string | null;
  actor_user_id: string | null;
  actor_email: string | null;
  actor_username: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface StorageNodeHealth {
  usage_growth_bytes_per_day: number | null;
  estimated_seconds_to_full: number | null;
  capacity_sample_count: number;
  capacity_sampled_at: string | null;
  node_id: string;
  node_name: string;
  status: string;
  capacity_bytes: number | null;
  used_bytes: number;
  last_heartbeat_at: string | null;
}

export interface ReplicationJobItem {
  job_id: string;
  file_id: string;
  version_id: string;
  job_type: string;
  status: string;
  target_count: number;
  attempt_count: number;
  max_attempts: number;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface PaginatedResponse<T> {
  items: T[];
  limit: number;
  offset: number;
  total: number;
}
