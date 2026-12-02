export interface User {
  id: number;
  username: string;
  kind: "user" | "device";
  is_admin: boolean;
  can_scanner: boolean;
  can_recall: boolean;
  all_talkgroups: boolean;
  theme: "light" | "dark" | "system";
  must_change_password: boolean;
  default_profile_id: number | null;
}

export interface Talkgroup {
  id: number;
  tgid: number;
  name: string;
  custom_name: string | null;
  placeholder: boolean;
  source_label: string | null;
  source_group: string | null;
  category_id: number | null;
  category: string | null;
  system_id: number;
  system: string;
  notify_activity: boolean;
  tone_monitor: boolean;
  last_seen_at: string | null;
}

export interface Radio {
  id: number;
  radio_id: number;
  alias: string | null;
  name: string;
  placeholder: boolean;
  source_alias: string | null;
  system_id: number;
  system: string;
  last_seen_at: string | null;
}

export interface GroupRef { id: number; title: string; address: string | null; case_number: string | null }
export interface PagingRef { id: number; status: string; definition: string | null; tone_a_hz: number; tone_b_hz: number; flagged: boolean }

export interface Transmission {
  id: number;
  started_at: string;
  duration_ms: number | null;
  system: string;
  system_id: number;
  talkgroup_id: number;
  tgid: number;
  talkgroup: string;
  category: string | null;
  radio_id: number | null;
  radio_alias: string | null;
  radio_name: string | null;
  talker_alias: string | null;
  frequency_hz: number | null;
  transcript: string | null;
  transcript_corrected: boolean;
  transcript_status: string;
  protected: boolean;
  audio_url: string | null;
  audio_type: string | null;
  groups?: GroupRef[];
  paging?: PagingRef[];
}

export interface PagingEvent {
  id: number;
  transmission_id: number;
  detected_at: string;
  talkgroup_id: number;
  talkgroup: string;
  tone_a_hz: number;
  tone_b_hz: number;
  tone_a_ms: number;
  tone_b_ms: number;
  status: "recognized" | "unknown";
  definition_id: number | null;
  definition: string | null;
  flagged: boolean;
  reviewed: boolean;
  preroll_s: number;
  postroll_s: number;
  association_rule: { group_ids: number[]; unrestricted_default: string; same_talkgroup_only: boolean } | null;
  notified: boolean;
  notes: string | null;
}
