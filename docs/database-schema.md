# Database Schema Reference

All tables are defined in SQLAlchemy 2.0 under `backend/app/models/` and managed by Alembic migrations in `backend/migrations/versions/`.

## A. Users & Access Control (`app/models/auth.py`)
- `roles`: `id`, `code` (unique: `super_admin`, `admin`, `agm_ags`, `branch_manager`, `salesperson`), `name`, `description`, `created_at`
- `permissions`: `id`, `code` (unique), `name`, `module`, `description`
- `role_permissions`: composite PK (`role_id`, `permission_id`)
- `users`: `id`, `username` (unique), `email` (unique), `full_name`, `hashed_password` (bcrypt), `branch_id` (FK -> `branches.id`), `employee_id` (FK -> `employees.id`), `is_active`, `last_login_at`, `created_at`, `updated_at`
- `user_roles`: `id`, `user_id` (FK), `role_id` (FK), unique(`user_id`, `role_id`)

## B. Events (`app/models/events.py`)
- `events`: `id`, `event_code` (unique), `event_name`, `start_date`, `end_date`, `event_year` (nullable), `is_year_confirmed` (bool), `status`, `description`, `created_at`, `updated_at`
- `event_source_targets`: `id`, `event_id` (FK), `source_name`, `branch_id` (FK nullable), `invite_target`, `display_order`, unique(`event_id`, `source_name`)

## C. Branches & Employees (`app/models/organization.py`)
- `branches`: `id`, `branch_code` (unique), `branch_name`, `location`, `city`, `is_participating` (bool — identifies the 5 participating Chennai branches), `is_active`, `created_at`, `updated_at`
- `employees`: `id`, `employee_code` (unique), `employee_name`, `normalized_name` (indexed), `current_branch_id` (FK), `designation`, `mobile_number`, `is_active`, `created_at`, `updated_at`
- `employee_branch_history`: `id`, `employee_id` (FK), `branch_id` (FK), `effective_from`, `effective_to` (nullable), `transfer_reason`, `created_at`
- `employee_name_aliases`: `id`, `alias_name` (unique), `normalized_alias` (indexed), `employee_id` (FK), `resolved_by_user_id` (FK), `created_at`

## D. Customers, Invitations & Attendance (`app/models/customers.py`)
- `customers`: `id`, `external_customer_id` (unique nullable), `customer_name`, `mobile_number` (indexed), `customer_category`, `gold_weight` (Numeric 12,3), `diamond_cts` (Numeric 12,3), `silver_weight` (Numeric 12,3), `notes`, `created_at`, `updated_at`
- `invitations`: `id`, `event_id` (FK), `customer_id` (FK), `source`, `inviting_employee_id` (FK nullable — null if unmatched/ambiguous), `original_inviter_name`, `inviting_branch_id` (FK nullable — frozen at invitation creation), `invitation_status`, `match_status`, `is_personal_invitation`, `source_import_id` (FK nullable), unique(`event_id`, `customer_id`)
- `event_attendance`: `id`, `invitation_id` (FK), `event_date` (Date — Feb 6 and Feb 7 stored as separate rows), `attendance_status` (`Attended`, `No-show`, `Not applicable`), `time_slot` (`Morning`, `Afternoon`, `Evening`), `remarks`, `recorded_by_user_id`, unique(`invitation_id`, `event_date`)

## E. Follow-ups (`app/models/followups.py`)
- `followup_types`: `id`, `code` (unique), `name` (`Telecall`, `RLS`, plus reserved placeholders), `description`, `is_active`, `is_system_placeholder`, `display_order`, `created_at`
- `followups`: `id`, `invitation_id` (FK), `followup_type_id` (FK), `followup_date`, `employee_id` (FK nullable), `response_status`, `remarks`, `source_import_id` (FK nullable), `external_row_hash`, `created_at`, `updated_at`

## F. Import Management (`app/models/imports.py`)
- `import_batches`: `id`, `event_id` (FK), `import_type`, `file_name`, `file_hash`, `sheet_name`, `status`, `column_mapping` (JSON/JSONB), `validation_anomalies` (JSON/JSONB), `summary_stats` (JSON/JSONB), `preview_payload` (JSON/JSONB), `uploaded_by_user_id`, `created_at`, `confirmed_at`
- `import_row_errors`: `id`, `import_batch_id` (FK), `row_number`, `severity`, `field_name`, `error_code`, `message`, `raw_row_data`, `resolution_status`, `resolved_by_user_id`, `resolved_at`, `created_at`
- `import_change_logs`: `id`, `import_batch_id` (FK), `row_number`, `entity_type`, `entity_id`, `action` (`new`, `updated`, `unchanged`, `conflict`, `rejected`), `diff_payload`, `created_at`

## G. Purchases, Cross-Branch Attribution & Incentives (`app/models/sales.py`)
- `purchases`: `id`, `event_id` (FK), `invoice_number` (unique), `invoice_date` (Date — evaluated against event dates), `purchasing_branch_id` (FK), `customer_id` (FK nullable), `external_customer_id`, `customer_name_raw`, `mobile_number_raw`, `total_amount` (Numeric 14,2), `net_amount` (Numeric 14,2), `gold_weight`, `diamond_cts`, `silver_weight`, `is_event_date_eligible` (bool), `reconciliation_status`, `source_import_id`
- `purchase_items`: `id`, `purchase_id` (FK), `item_description`, `category`, `quantity`, `gross_weight`, `net_weight`, `diamond_cts`, `item_amount`, `metadata_json`
- `purchase_attributions`: `id`, `purchase_id` (FK unique), `invitation_id` (FK), `original_inviting_employee_id` (FK), `original_inviting_branch_id` (FK), `purchasing_branch_id` (FK), `is_cross_branch`, `attribution_status`, `attribution_notes`
- `purchase_reconciliation_queue`: `id`, `purchase_id` (FK unique), `reason`, `candidate_customer_ids`, `status`, `resolved_customer_id`, `resolved_by_user_id`, `resolved_at`, `notes`
- `purchase_adjustments`: `id`, `purchase_id` (FK), `adjustment_type` (`return`, `cancellation`, `partial_return`, `correction`), `adjustment_date`, `adjustment_amount`, `reason`, `reference_credit_note`, `created_by_user_id`, `created_at`
- `incentive_policies`: `id`, `event_id` (FK), `policy_name`, `status` (`pending_management_approval`, `active`, `archived`), `is_calculation_enabled` (bool, default false), `formula_config` (JSON/JSONB), `notes`, `approved_by_user_id`, `approved_at`
- `incentives`: `id`, `event_id` (FK), `policy_id` (FK), `purchase_attribution_id` (FK unique), `employee_id` (FK), `branch_id` (FK), `eligible_amount`, `calculated_incentive_amount` (nullable while policy pending), `status`
- `incentive_approvals`: `id`, `incentive_id` (FK), `action`, `approved_by_user_id`, `remarks`, `created_at`

## H. Settings & Audit (`app/models/system.py`)
- `system_settings`: `id`, `setting_key` (unique), `setting_value`, `description`, `is_pending_confirmation`, `updated_by_user_id`, `updated_at`
- `audit_logs`: `id`, `user_id`, `action`, `module`, `entity_type`, `entity_id`, `details`, `ip_address`, `created_at`
