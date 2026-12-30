export type RoleCode = "super_admin" | "admin" | "agm_ags" | "branch_manager" | "salesperson";

export interface Role {
  id: number;
  code: RoleCode;
  name: string;
  description?: string | null;
}

export interface User {
  id: number;
  username: string;
  email: string;
  full_name: string;
  branch_id?: number | null;
  branch_name?: string | null;
  employee_id?: number | null;
  employee_name?: string | null;
  is_active: boolean;
  roles: Role[];
  permissions: string[];
  last_login_at?: string | null;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in_minutes: number;
  user: User;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface Branch {
  id: number;
  branch_code: string;
  branch_name: string;
  location?: string | null;
  city?: string | null;
  is_participating: boolean;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface EmployeeBranchHistory {
  id: number;
  employee_id: number;
  branch_id: number;
  branch_name?: string | null;
  effective_from: string;
  effective_to?: string | null;
  transfer_reason?: string | null;
  created_at: string;
}

export interface Employee {
  id: number;
  employee_code: string;
  employee_name: string;
  normalized_name: string;
  current_branch_id?: number | null;
  current_branch_name?: string | null;
  designation?: string | null;
  mobile_number?: string | null;
  is_active: boolean;
  branch_history: EmployeeBranchHistory[];
  created_at: string;
  updated_at: string;
}

export interface EventSourceTarget {
  id?: number;
  source_name: string;
  branch_id?: number | null;
  branch_name?: string | null;
  invite_target: number;
  display_order: number;
}

export interface EventItem {
  id: number;
  event_code: string;
  event_name: string;
  start_date?: string | null;
  end_date?: string | null;
  event_year?: number | null;
  is_year_confirmed: boolean;
  status: string;
  description?: string | null;
  total_target: number;
  source_targets: EventSourceTarget[];
  created_at: string;
  updated_at: string;
}

export interface AttendanceRecord {
  id: number;
  invitation_id: number;
  event_date: string;
  attendance_status: string;
  time_slot?: string | null;
  remarks?: string | null;
  created_at: string;
  updated_at: string;
}

export interface FollowupType {
  id: number;
  code: string;
  name: string;
  description?: string | null;
  is_active: boolean;
  is_system_placeholder: boolean;
  display_order: number;
}

export interface FollowupRecord {
  id: number;
  invitation_id: number;
  customer_name?: string | null;
  external_customer_id?: string | null;
  followup_type_id: number;
  followup_type_name?: string | null;
  followup_date: string;
  employee_id?: number | null;
  employee_name?: string | null;
  response_status: string;
  remarks?: string | null;
  source_import_id?: number | null;
  created_at: string;
}

export interface InvitationBrief {
  id: number;
  event_id: number;
  event_name?: string | null;
  source: string;
  inviting_employee_id?: number | null;
  inviting_employee_name?: string | null;
  original_inviter_name?: string | null;
  inviting_branch_id?: number | null;
  inviting_branch_name?: string | null;
  invitation_status: string;
  match_status: string;
  is_personal_invitation: boolean;
  attendance_records: AttendanceRecord[];
  followups: FollowupRecord[];
}

export interface Customer {
  id: number;
  external_customer_id?: string | null;
  customer_name: string;
  mobile_number?: string | null;
  customer_category?: string | null;
  gold_weight: string;
  diamond_cts: string;
  silver_weight: string;
  notes?: string | null;
  is_active?: boolean;
  sheet_sync_status?: string | null;
  last_synced_at?: string | null;
  invitations: InvitationBrief[];
  created_at: string;
  updated_at: string;
}

export interface Invitation {
  id: number;
  event_id: number;
  event_name?: string | null;
  customer_id: number;
  external_customer_id?: string | null;
  customer_name: string;
  mobile_number?: string | null;
  customer_category?: string | null;
  gold_weight: string;
  diamond_cts: string;
  silver_weight: string;
  source: string;
  inviting_employee_id?: number | null;
  inviting_employee_name?: string | null;
  original_inviter_name?: string | null;
  inviting_branch_id?: number | null;
  inviting_branch_name?: string | null;
  invitation_status: string;
  match_status: string;
  is_personal_invitation: boolean;
  is_active?: boolean;
  last_synced_at?: string | null;
  attendance_records: AttendanceRecord[];
  created_at: string;
  updated_at: string;
}

export interface PurchaseItem {
  id: number;
  item_description: string;
  category?: string | null;
  quantity: string;
  gross_weight?: string | null;
  net_weight?: string | null;
  diamond_cts?: string | null;
  item_amount: string;
}

export interface PurchaseAttribution {
  id: number;
  purchase_id: number;
  invoice_number?: string | null;
  invoice_date?: string | null;
  customer_name?: string | null;
  external_customer_id?: string | null;
  total_amount?: string | null;
  net_amount?: string | null;
  invitation_id?: number | null;
  original_inviting_employee_id: number;
  original_inviting_employee_name?: string | null;
  original_inviting_branch_id: number;
  original_inviting_branch_name?: string | null;
  purchasing_branch_id: number;
  purchasing_branch_name?: string | null;
  is_cross_branch: boolean;
  attribution_status: string;
  attribution_notes?: string | null;
  created_at: string;
}

export interface PurchaseAdjustment {
  id: number;
  purchase_id: number;
  adjustment_type: string;
  adjustment_date: string;
  adjustment_amount: string;
  reason: string;
  reference_credit_note?: string | null;
  created_at: string;
}

export interface Purchase {
  id: number;
  event_id?: number | null;
  invoice_number: string;
  invoice_date: string;
  purchasing_branch_id: number;
  purchasing_branch_name?: string | null;
  customer_id?: number | null;
  customer_name?: string | null;
  external_customer_id?: string | null;
  customer_name_raw?: string | null;
  mobile_number_raw?: string | null;
  total_amount: string;
  net_amount: string;
  gold_weight: string;
  diamond_cts: string;
  silver_weight: string;
  is_event_date_eligible: boolean;
  reconciliation_status: string;
  items: PurchaseItem[];
  attribution?: PurchaseAttribution | null;
  adjustments: PurchaseAdjustment[];
  created_at: string;
}

export interface IncentivePolicy {
  id: number;
  event_id?: number | null;
  policy_name: string;
  status: string;
  is_calculation_enabled: boolean;
  formula_config: Record<string, unknown>;
  notes?: string | null;
  approved_at?: string | null;
}

export interface Incentive {
  id: number;
  event_id: number;
  policy_id?: number | null;
  purchase_attribution_id: number;
  invoice_number?: string | null;
  customer_name?: string | null;
  employee_id: number;
  employee_name?: string | null;
  branch_id: number;
  branch_name?: string | null;
  purchasing_branch_name?: string | null;
  is_cross_branch: boolean;
  eligible_amount: string;
  calculated_incentive_amount?: string | null;
  status: string;
  created_at: string;
}

export interface ReconciliationQueueItem {
  id: number;
  purchase_id: number;
  invoice_number?: string | null;
  invoice_date?: string | null;
  purchasing_branch_name?: string | null;
  customer_name_raw?: string | null;
  external_customer_id?: string | null;
  mobile_number_raw?: string | null;
  total_amount?: string | null;
  reason: string;
  candidate_customer_ids?: number[] | null;
  status: string;
  resolved_customer_id?: number | null;
  notes?: string | null;
  created_at: string;
}

export interface ImportPreviewResponse {
  batch_id: number;
  event_id: number;
  file_name: string;
  file_hash: string;
  detected_sheets: string[];
  selected_sheet: string;
  header_row: number;
  detected_columns: { column_letter: string; header: string; key: string }[];
  column_mapping: Record<string, string | null>;
  validation_anomalies: {
    code: string;
    severity: string;
    sqref: string;
    column_letter?: string;
    column_header?: string;
    validation_type: string;
    formula1?: string;
    message: string;
  }[];
  section_a_targets: { row: number; source: string; invite_target: number | string }[];
  summary: {
    total_non_empty_rows: number;
    blank_rows_skipped: number;
    new_count: number;
    updated_count: number;
    unchanged_count: number;
    conflicting_count: number;
    rejected_count: number;
    employee_matched_count: number;
    employee_ambiguous_count: number;
    employee_unmatched_count: number;
    error_count: number;
    warning_count: number;
    applied_new?: number;
    applied_updated?: number;
    skipped_unchanged?: number;
    skipped_conflicts?: number;
  };
  rows: {
    row_number: number;
    classification: string;
    external_customer_id?: string | null;
    customer_name?: string | null;
    mobile_number?: string | null;
    customer_category?: string | null;
    source?: string | null;
    original_inviter_name?: string | null;
    employee_match_status: string;
    matched_employee_id?: number | null;
    matched_employee_name?: string | null;
    candidate_employees: { id: number; employee_code: string; employee_name: string }[];
    invitation_status: string;
    feb6_attendance?: string | null;
    feb6_slot?: string | null;
    feb7_attendance?: string | null;
    feb7_slot?: string | null;
    errors: { field?: string; code: string; message: string }[];
    warnings: { field?: string; code: string; message: string }[];
    changes: Record<string, unknown>;
  }[];
  status: string;
}

export interface ImportBatchOut {
  id: number;
  event_id: number;
  import_type: string;
  file_name: string;
  file_hash: string;
  sheet_name: string;
  status: string;
  validation_anomalies: Record<string, unknown>[];
  summary_stats: Record<string, number | null>;
  created_at: string;
  confirmed_at?: string | null;
}

export interface WorksheetSectionACellValue {
  coordinate: string;
  value: string | number | boolean | null;
  display_value?: string | null;
  formula?: string | null;
  value_type: string;
}

export interface WorksheetSectionAColumn {
  key: string;
  label: string;
  col_index: number;
  col_letter: string;
}

export interface WorksheetSectionARow {
  row_number: number;
  source: string;
  canonical_source?: string | null;
  is_total_row: boolean;
  invite_target?: number | string | null;
  personal_invitation?: number | string | null;
  confirmed_customers?: number | string | null;
  gold_weight?: number | string | null;
  diamond_cts?: number | string | null;
  cells?: Record<string, WorksheetSectionACellValue>;
}

export interface WorksheetSnapshot {
  has_snapshot: boolean;
  source_id?: number | null;
  snapshot_id?: number | null;
  revision_number: number;
  spreadsheet_id?: string | null;
  spreadsheet_title?: string | null;
  worksheet_name?: string | null;
  used_range?: string | null;
  row_count: number;
  column_count: number;
  populated_cell_count: number;
  content_hash?: string | null;
  captured_at?: string | null;
  last_synced_at?: string | null;
  last_sync_status?: string | null;
  last_error_message?: string | null;
  section_a_present: boolean;
  section_a_title?: string | null;
  section_a_sheet_banners?: string[];
  section_a_header_row?: number | null;
  section_a_columns: WorksheetSectionAColumn[];
  section_a_rows: WorksheetSectionARow[];
  section_a_totals?: WorksheetSectionARow | null;
  section_b_meta: {
    title?: string | null;
    header_row?: number;
    data_start_row?: number;
    columns?: WorksheetSectionBColumn[];
    non_empty_row_count?: number;
  } & Record<string, unknown>;
}

export interface WorksheetSectionBColumn {
  column_letter: string;
  column_index: number;
  header: string;
  key: string;
}

export interface WorksheetSectionBCell {
  coordinate: string;
  value?: string | null;
  display_value?: string | null;
  formula?: string | null;
  value_type: string;
}

export interface WorksheetSectionBRow {
  row_number: number;
  cells: Record<string, WorksheetSectionBCell>;
}

export interface SectionBColumnRoles {
  cust_id?: string | null;
  customer_name?: string | null;
  mobile_number?: string | null;
  customer_category?: string | null;
  source?: string | null;
  inviter_name?: string | null;
  gold_weight?: string | null;
  diamond_cts?: string | null;
  silver_weight?: string | null;
  feb6?: string | null;
  feb6_session?: string | null;
  feb7?: string | null;
  feb7_session?: string | null;
}

export interface SectionBDistributionBucket {
  key: string;
  label: string;
  count: number;
  gold_weight: number;
  diamond_cts: number;
  silver_weight: number;
}

export interface SectionBSessionCount {
  key: string;
  label: string;
  count: number;
}

export interface SectionBDateBreakdown {
  key: string;
  label: string;
  count: number;
  sessions: SectionBSessionCount[];
}

export interface SectionBSessionDistribution {
  key: string;
  label: string;
  feb6_count: number;
  feb7_count: number;
  total_count: number;
}

export interface WorksheetSectionBAnalytics {
  total_customers: number;
  total_gold_weight: number;
  total_diamond_cts: number;
  total_silver_weight: number;
  feb6_count: number;
  feb7_count: number;
  category_distribution: SectionBDistributionBucket[];
  source_distribution: SectionBDistributionBucket[];
  date_distribution: SectionBDateBreakdown[];
  session_distribution: SectionBSessionDistribution[];
}

export interface WorksheetSectionBResponse {
  has_snapshot: boolean;
  source_id?: number | null;
  snapshot_id?: number | null;
  revision_number: number;
  spreadsheet_title?: string | null;
  worksheet_name?: string | null;
  used_range?: string | null;
  captured_at?: string | null;
  last_synced_at?: string | null;
  last_checked_at?: string | null;
  last_webhook_at?: string | null;
  last_sync_status?: string | null;
  last_error_message?: string | null;
  section_b_title?: string | null;
  header_row?: number | null;
  data_start_row?: number | null;
  columns: WorksheetSectionBColumn[];
  column_roles?: SectionBColumnRoles;
  source_options: string[];
  category_options?: string[];
  analytics?: WorksheetSectionBAnalytics | null;
  items: WorksheetSectionBRow[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface DashboardResponse {
  event: {
    id: number;
    event_code: string;
    event_name: string;
    start_date?: string | null;
    end_date?: string | null;
    event_year?: number | null;
    is_year_confirmed: boolean;
    status: string;
  } | null;
  kpis: {
    total_target: number | string | null;
    total_customers?: number;
    total_employees?: number;
    total_invited: number;
    personal_invitations: number | string | null;
    confirmed_customers: number | string | null;
    pending_responses: number;
    followups_completed: number;
    followups_pending?: number;
    unmatched_inviters: number;
    attendance_total_unique: number;
    day1_attended: number;
    day2_attended: number;
    gold_weight: number | string | null;
    diamond_cts: number | string | null;
    silver_weight: number;
    purchase_count: number;
    eligible_purchase_count: number;
    eligible_purchase_amount: number;
    cross_branch_purchase_count: number;
    incentive_policy_enabled: boolean;
    incentive_records_count: number;
    incentive_total_calculated?: number | null;
  };
  section_a_source?: boolean;
  worksheet_snapshot?: {
    snapshot_id?: number | null;
    revision_number?: number;
    worksheet_name?: string | null;
    used_range?: string | null;
    section_a_title?: string | null;
    captured_at?: string | null;
    last_synced_at?: string | null;
    last_sync_status?: string | null;
    last_error_message?: string | null;
  } | null;
  source_progress: {
    row_number?: number;
    source: string;
    canonical_source?: string;
    invite_target: number | string | null;
    invited: number | string | null;
    personal_invitations: number | string | null;
    confirmed: number | string | null;
    gold_weight: number | string | null;
    diamond_cts: number | string | null;
    silver_weight: number;
    cells?: Record<string, WorksheetSectionACellValue>;
  }[];
  source_totals?: {
    row_number?: number;
    source: string;
    invite_target: number | string | null;
    invited: number | string | null;
    personal_invitations: number | string | null;
    confirmed: number | string | null;
    gold_weight: number | string | null;
    diamond_cts: number | string | null;
    silver_weight: number;
    cells?: Record<string, WorksheetSectionACellValue>;
  };
  branch_progress: {
    branch_id: number;
    branch_code: string;
    branch_name: string;
    invite_target: number;
    invited: number;
    confirmed: number;
    attended: number;
    followups: number;
    gold_weight: number;
    diamond_cts: number;
  }[];
  employee_performance: {
    employee_id: number;
    employee_name: string;
    branch_name: string;
    invited: number;
    confirmed: number;
    followups: number;
    attended: number;
    gold_weight: number;
    diamond_cts: number;
  }[];
}

export interface LiveSyncRevision {
  revision: string;
  snapshot_revision?: number;
  snapshot_captured_at?: string | null;
  active_sources_count: number;
  last_synced_at?: string | null;
  last_checked_at?: string | null;
  last_webhook_at?: string | null;
  webhook_event_count?: number;
  last_run_status?: string | null;
  last_run_type?: string | null;
  last_sync_status?: string | null;
  last_error_message?: string | null;
  sync_enabled: boolean;
  poll_interval_seconds: number;
}
