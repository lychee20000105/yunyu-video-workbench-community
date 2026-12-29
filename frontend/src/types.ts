export type NavKey = "agent" | "production" | "shortvideo" | "templates" | "publishing" | "data" | "settings";

export interface AuthUser {
  id: string;
  username: string;
  display_name: string;
  role: string;
  phone?: string;
  status?: string;
  credit_account_id?: string;
  must_change_password?: boolean;
}

export interface AccountIntake {
  id?: string;
  status?: "draft" | "completed" | "needs_review" | string;
  completed_step?: number;
  payload?: Record<string, any>;
}

export interface OperatingAccount {
  id: string;
  name: string;
  merchant_project_code?: string;
  merchant_name?: string;
  owner_display_name?: string;
  platform?: string;
  visibility?: "private" | "team" | string;
  status?: string;
  profile?: Record<string, any>;
  intake?: AccountIntake;
}

export interface UserPreferences {
  layout_density: "comfortable" | "compact";
  sidebar_mode: "expanded" | "compact";
  default_page: NavKey;
  artifact_panel_default: boolean;
  reduce_motion: boolean;
  theme: "light" | "dark" | "system";
  agent_response_style: "concise" | "balanced" | "detailed";
  default_platform: "douyin" | "xiaohongshu" | "wechat";
  auto_memory: boolean;
  show_advanced_details: boolean;
}

export interface Thread {
  id: string;
  title: string;
  updated_at: string;
  archived: boolean;
}

export interface Message {
  id?: string;
  role: "user" | "assistant";
  content: string;
  pending?: boolean;
  error?: boolean;
  metadata?: Record<string, unknown>;
}

export interface Artifact {
  id: string;
  run_id: string;
  thread_id: string;
  kind: string;
  title: string;
  content: string;
  metadata?: Record<string, unknown>;
  created_at: string;
}

export interface TemplateItem {
  id: string;
  type: "copy" | "voice" | "editing" | "video";
  name: string;
  description?: string;
  tags?: string[];
  builtin?: boolean;
  source?: string;
  is_mine?: boolean;
  can_edit?: boolean;
  can_delete?: boolean;
  available?: boolean;
  availability_reason?: string;
  has_preview?: boolean;
  preview_url?: string;
  preview_kind?: "text" | "audio" | "video";
  payload?: Record<string, unknown>;
  created_at?: string;
  updated_at?: string;
}

export interface VoiceProfile {
  name: string;
  engine?: string;
  display_name?: string;
  reference_audio?: string;
  preview_url?: string;
  status?: string;
}
