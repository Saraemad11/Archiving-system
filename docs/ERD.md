# مخطط قاعدة البيانات (ERD)

مُولَّد تلقائيًا من نماذج SQLAlchemy (`backend/scripts/gen_docs.py`). عدد الجداول: **72**. كل المفاتيح الأساسية ULID (26 حرفًا) ما لم يُذكر غير ذلك.

## الهوية والصلاحيات

```mermaid
erDiagram
  users {
    string id PK
    string username UK
    string email UK
    string display_name
    string password_hash
    string status
    boolean must_change_password
    datetime password_changed_at
    integer failed_logins
    datetime locked_until
    datetime last_login_at
    datetime last_activity_at
    boolean mfa_enabled
    text mfa_secret_enc
    text mfa_pending_secret_enc
    datetime mfa_enrolled_at
    string clearance_level_id FK
    string employee_id FK
    string preferred_lang
    boolean is_service_account
    boolean is_demo
    text status_reason
    string created_by
    datetime created_at
    datetime updated_at
  }
  roles {
    string id PK
    string code UK
    string name_ar
    string name_en
    text description
    boolean is_system
    boolean is_protected
    boolean requires_mfa
    datetime created_at
    datetime updated_at
  }
  permissions {
    string code PK
    string category
    string name_ar
    string name_en
    text description
    boolean is_sensitive
  }
  role_permissions {
    string role_id PK
    string permission_code PK
  }
  user_roles {
    string id PK
    string user_id FK
    string role_id FK
    string scope
    string scope_org_unit_id FK
    boolean include_subunits
    datetime valid_from
    datetime valid_until
    string assigned_by
    text reason
    datetime created_at
  }
  user_sessions {
    string id PK
    string user_id FK
    string token_hash UK
    string csrf_token
    string ip
    string user_agent
    datetime mfa_verified_at
    boolean pending_mfa
    datetime created_at
    datetime last_seen_at
    datetime expires_at
    datetime revoked_at
    string revoked_reason
  }
  api_clients {
    string id PK
    string name
    string key_prefix UK
    string key_hash
    json scopes
    string service_user_id FK
    boolean is_active
    datetime expires_at
    datetime last_used_at
    string created_by
    datetime created_at
  }
  roles ||--o{ role_permissions : "role_id"
  users ||--o{ user_roles : "user_id"
  roles ||--o{ user_roles : "role_id"
  users ||--o{ user_sessions : "user_id"
  users ||--o{ api_clients : "service_user_id"
```

## الهيكل التنظيمي والسلطات

```mermaid
erDiagram
  org_units {
    string id PK
    string parent_id FK
    string code UK
    string name_ar
    string name_en
    string unit_type
    text description
    text responsibilities
    string manager_employee_id FK
    string status
    text source_note
    string approved_by
    datetime approved_at
    string approval_ref
    date valid_from
    date valid_to
    integer sort_order
    boolean is_demo
    string created_by
    datetime created_at
    datetime updated_at
  }
  positions {
    string id PK
    string org_unit_id FK
    string code UK
    string title_ar
    string title_en
    integer admin_level
    boolean is_manager
    text responsibilities
    string status
    string approved_by
    datetime approved_at
    boolean is_demo
    datetime created_at
    datetime updated_at
  }
  employees {
    string id PK
    string employee_no UK
    string full_name_ar
    string full_name_en
    string photo_file_id FK
    text national_id_enc
    string national_id_hash UK
    string national_id_last4
    text birth_date_enc
    string gender
    text address_enc
    text emergency_contact_enc
    string phone
    string email
    date hire_date
    string contract_type
    string employment_status
    string work_location
    string job_grade
    string primary_org_unit_id FK
    string primary_position_id FK
    text responsibilities
    boolean is_demo
    string created_by
    datetime created_at
    datetime updated_at
  }
  employee_positions {
    string id PK
    string employee_id FK
    string position_id FK
    string org_unit_id FK
    string assignment_type
    boolean is_primary
    date start_date
    date end_date
    string source_ref
    string created_by
    datetime created_at
  }
  employee_history {
    string id PK
    string employee_id FK
    string event_type
    string title
    json details
    date effective_date
    string recorded_by
    datetime created_at
  }
  org_relations {
    string id PK
    string relation_type
    string party_a_id FK
    string party_b_id FK
    text scope_note
    string source_type
    string source_ref
    date start_date
    date end_date
    string status
    string created_by
    string approved_by
    datetime created_at
  }
  authorities {
    string id PK
    string employee_id FK
    string position_id FK
    string authority_type
    string action_code
    string action_label_ar
    string scope_org_unit_id FK
    boolean include_subunits
    json limits
    boolean requires_higher_approval
    string source_type
    string source_ref
    string delegated_from_id FK
    date start_date
    date end_date
    string status
    text notes
    string created_by
    string approved_by
    datetime approved_at
    datetime created_at
    datetime updated_at
  }
  department_relations {
    string id PK
    string unit_a_id FK
    string unit_b_id FK
    string relation_type
    text description
    string coordinator_employee_id FK
    string communication_mode
    string status
    datetime created_at
  }
  responsibilities {
    string id PK
    string owner_type
    string owner_id
    string title
    text description
    string shared_with_unit_id FK
    string source_ref
    string status
    datetime created_at
  }
  employees ||--o{ org_units : "manager_employee_id"
  org_units ||--o{ positions : "org_unit_id"
  org_units ||--o{ employees : "primary_org_unit_id"
  positions ||--o{ employees : "primary_position_id"
  employees ||--o{ employee_positions : "employee_id"
  positions ||--o{ employee_positions : "position_id"
  org_units ||--o{ employee_positions : "org_unit_id"
  employees ||--o{ employee_history : "employee_id"
  employees ||--o{ org_relations : "party_a_id"
  employees ||--o{ org_relations : "party_b_id"
  employees ||--o{ authorities : "employee_id"
  positions ||--o{ authorities : "position_id"
  org_units ||--o{ authorities : "scope_org_unit_id"
  org_units ||--o{ department_relations : "unit_a_id"
  org_units ||--o{ department_relations : "unit_b_id"
  employees ||--o{ department_relations : "coordinator_employee_id"
  org_units ||--o{ responsibilities : "shared_with_unit_id"
```

## الموارد البشرية

```mermaid
erDiagram
  attendance {
    string id PK
    string employee_id FK
    date work_date
    datetime check_in
    datetime check_out
    string status
    string source
    text notes
    string recorded_by
    datetime created_at
    datetime updated_at
  }
  leave_types {
    string id PK
    string code UK
    string name_ar
    string name_en
    float annual_days
    boolean requires_balance
    boolean is_active
    boolean is_demo
  }
  leave_balances {
    string id PK
    string employee_id FK
    string leave_type_id FK
    integer year
    float entitled_days
    float used_days
    float adjusted_days
    datetime updated_at
  }
  leave_requests {
    string id PK
    string employee_id FK
    string leave_type_id FK
    date start_date
    date end_date
    float days
    text reason
    string status
    string request_id FK
    string decided_by
    datetime decided_at
    string created_by
    datetime created_at
  }
  performance_reviews {
    string id PK
    string employee_id FK
    string reviewer_user_id FK
    string period_label
    date period_start
    date period_end
    json criteria
    float overall_score
    string rating
    text strengths
    text improvements
    string status
    datetime acknowledged_at
    datetime created_at
    datetime updated_at
  }
  employee_documents {
    string id PK
    string employee_id FK
    string document_id FK
    string kind
    text notes
    string created_by
    datetime created_at
  }
  leave_types ||--o{ leave_balances : "leave_type_id"
  leave_types ||--o{ leave_requests : "leave_type_id"
```

## الأرشيف والمستندات

```mermaid
erDiagram
  confidentiality_levels {
    string id PK
    string code UK
    string name_ar
    string name_en
    integer rank
    string color
    string metadata_visibility
    string original_access
    boolean watermark
    boolean allow_download
    boolean allow_print
    boolean require_mfa
    boolean cover_shows_subject
    text description
    boolean is_system
    boolean is_active
  }
  document_categories {
    string id PK
    string parent_id FK
    string code UK
    string name_ar
    string name_en
  }
  retention_policies {
    string id PK
    string code UK
    string name_ar
    integer retain_years
    string after_action
    text description
    string status
  }
  document_types {
    string id PK
    string code UK
    string name_ar
    string name_en
    string category_id FK
    string default_confidentiality_id FK
    string retention_policy_id FK
    json fields_schema
    boolean requires_cover
    json applies_to
    boolean is_active
    boolean is_system
    datetime created_at
  }
  stored_files {
    string id PK
    string storage_key UK
    string original_name
    string mime
    biginteger size
    string sha256
    string enc_alg
    text wrapped_key
    string key_id
    string scan_status
    text scan_detail
    integer page_count
    string created_by
    datetime created_at
    datetime shredded_at
  }
  documents {
    string id PK
    string doc_code UK
    string verify_ref UK
    string title
    text summary
    string document_type_id FK
    string category_id FK
    string confidentiality_level_id FK
    string department_id FK
    string owner_user_id FK
    string access_manager_user_id FK
    string source
    string status
    date doc_date
    integer page_count
    string current_version_id
    string official_version_id
    boolean is_locked
    boolean legal_hold
    json metadata_fields
    string retention_policy_id FK
    string created_by FK
    datetime created_at
    datetime updated_at
    datetime disposed_at
  }
  document_versions {
    string id PK
    string document_id FK
    integer version_no
    string file_id FK
    string uploaded_by FK
    datetime uploaded_at
    text change_description
    string review_status
    string approval_status
    boolean is_official
    boolean is_draft
  }
  document_texts {
    string version_id PK
    string document_id FK
    text text
    string method
    datetime created_at
  }
  document_relationships {
    string id PK
    string from_document_id FK
    string to_document_id FK
    string relation_type
    string created_by
    datetime created_at
  }
  document_access_grants {
    string id PK
    string document_id FK
    string grantee_type
    string grantee_id
    json actions
    datetime starts_at
    datetime expires_at
    string source
    string source_id
    string granted_by
    datetime granted_at
    datetime revoked_at
    string revoked_by
    text revoke_reason
    boolean expiry_notified
  }
  access_requests {
    string id PK
    string request_no UK
    string requester_id FK
    string document_id FK
    json actions
    text reason
    text business_purpose
    integer duration_hours
    string status
    string reviewer_user_id FK
    string decided_by
    datetime decided_at
    text decision_reason
    text info_note
    integer escalation_level
    datetime escalated_at
    string grant_id
    datetime created_at
    datetime updated_at
  }
  archive_records {
    string id PK
    string archive_number UK
    string document_id FK
    string archived_by FK
    datetime archived_at
    string physical_location
    string retention_policy_id FK
    date retention_until
    json completeness
    text notes
    string status
  }
  cover_templates {
    string id PK
    string name
    boolean is_default
    json config
    string updated_by
    datetime updated_at
  }
  cover_letters {
    string id PK
    string cover_no UK
    string document_id FK
    string letter_id FK
    string template_id FK
    json snapshot
    integer revision
    string generated_by FK
    datetime generated_at
    integer print_count
  }
  file_access_tokens {
    string id PK
    string token_hash UK
    string user_id FK
    string version_id FK
    string purpose
    datetime expires_at
    datetime used_at
    string ip
    datetime created_at
  }
  document_categories ||--o{ document_types : "category_id"
  confidentiality_levels ||--o{ document_types : "default_confidentiality_id"
  retention_policies ||--o{ document_types : "retention_policy_id"
  document_types ||--o{ documents : "document_type_id"
  document_categories ||--o{ documents : "category_id"
  confidentiality_levels ||--o{ documents : "confidentiality_level_id"
  retention_policies ||--o{ documents : "retention_policy_id"
  documents ||--o{ document_versions : "document_id"
  stored_files ||--o{ document_versions : "file_id"
  document_versions ||--o{ document_texts : "version_id"
  documents ||--o{ document_texts : "document_id"
  documents ||--o{ document_relationships : "from_document_id"
  documents ||--o{ document_relationships : "to_document_id"
  documents ||--o{ document_access_grants : "document_id"
  documents ||--o{ access_requests : "document_id"
  documents ||--o{ archive_records : "document_id"
  retention_policies ||--o{ archive_records : "retention_policy_id"
  documents ||--o{ cover_letters : "document_id"
  cover_templates ||--o{ cover_letters : "template_id"
  document_versions ||--o{ file_access_tokens : "version_id"
```

## المراسلات والإرسال

```mermaid
erDiagram
  letters {
    string id PK
    string direction
    string letter_number UK
    string document_id FK
    string request_id FK
    string related_incoming_id FK
    string subject
    text summary
    string subject_type
    date letter_date
    datetime registered_at
    datetime issue_date
    string external_entity
    string external_ref_number
    date external_ref_date
    string contact_name
    string recipient_type
    string recipient_unit_id FK
    string department_id FK
    string responsible_user_id FK
    string prepared_by FK
    string reviewed_by FK
    string approved_by FK
    string issued_by FK
    string document_type_id FK
    string confidentiality_level_id FK
    string priority
    date deadline
    text required_action
    integer attachments_count
    integer pages_count
    string receipt_method
    string receiving_branch
    string received_by_user_id FK
    string sending_method
    string status
    string archive_status
    string created_by FK
    datetime created_at
    datetime updated_at
  }
  dispatch_records {
    string id PK
    string letter_id FK
    string request_id FK
    integer attempt_no
    string previous_attempt_id FK
    string method
    string recipient_name
    string recipient_org
    string recipient_type
    string recipient_email
    text recipient_address
    string courier_name
    string tracking_no
    string status
    string prepared_by FK
    string sent_by FK
    datetime sent_at
    text failure_reason
    text notes
    string provider_message_id
    datetime created_at
    datetime updated_at
  }
  delivery_records {
    string id PK
    string dispatch_id FK
    string received_by_name
    datetime received_at
    string recipient_reference_no
    string recipient_branch
    string evidence_document_id FK
    text notes
    string confirmed_by FK
    datetime created_at
  }
  communications {
    string id PK
    string comm_number UK
    string parent_id FK
    string kind
    string sender_user_id FK
    string sender_unit_id FK
    string recipient_user_id FK
    string recipient_unit_id FK
    string subject
    text body
    string priority
    string confidentiality_level_id FK
    string request_id FK
    string document_id FK
    string status
    boolean via_hierarchy
    datetime read_at
    datetime created_at
  }
  letters ||--o{ dispatch_records : "letter_id"
  dispatch_records ||--o{ delivery_records : "dispatch_id"
```

## الطلبات والمهام ومسارات العمل

```mermaid
erDiagram
  request_types {
    string id PK
    string code UK
    string name_ar
    string name_en
    string category
    string workflow_id FK
    string numbering_key
    json closure_rules
    json fields_schema
    boolean is_active
    boolean is_system
    datetime created_at
  }
  requests {
    string id PK
    string request_number UK
    string request_type_id FK
    string title
    text description
    string owner_user_id FK
    string department_id FK
    string priority
    datetime deadline
    string status
    string confidentiality_level_id FK
    json custom_fields
    string current_instance_id
    string source_entity_type
    string source_entity_id
    string external_ref
    text delay_reason
    datetime submitted_at
    datetime closed_at
    string closed_by
    string created_by
    datetime created_at
    datetime updated_at
  }
  request_assignees {
    string id PK
    string request_id FK
    string user_id FK
    string role
    string assigned_by
    boolean is_active
    datetime created_at
  }
  request_documents {
    string id PK
    string request_id FK
    string document_id FK
    string link_role
    string linked_by
    datetime created_at
  }
  request_closures {
    string id PK
    string request_id FK
    datetime closed_at
    string closed_by
    json checklist
    text note
    datetime reopened_at
    string reopened_by
    text reopen_reason
    text reopen_actions
  }
  comments {
    string id PK
    string entity_type
    string entity_id
    string request_id FK
    string parent_id FK
    string author_id FK
    text body
    string stage_key
    datetime created_at
    datetime edited_at
  }
  tasks {
    string id PK
    string task_number UK
    string request_id FK
    string parent_task_id FK
    string stage_instance_id FK
    string title
    text description
    string status
    string priority
    string department_id FK
    datetime start_at
    datetime due_at
    datetime completed_at
    integer progress
    boolean is_required
    text delay_reason
    text block_reason
    integer escalation_level
    datetime last_escalated_at
    datetime reminder_sent_at
    string source
    string created_by FK
    datetime created_at
    datetime updated_at
  }
  task_assignees {
    string id PK
    string task_id FK
    string user_id FK
    string role
    string delegated_from_user_id FK
    string assigned_by
    boolean is_active
    datetime assigned_at
    datetime ended_at
  }
  task_dependencies {
    string id PK
    string task_id FK
    string depends_on_id FK
    datetime created_at
  }
  task_attachments {
    string id PK
    string task_id FK
    string document_id FK
    string added_by
    datetime created_at
  }
  external_task_links {
    string id PK
    string task_id FK
    string system
    string external_id
    string sync_status
    datetime last_synced_at
    datetime created_at
  }
  workflows {
    string id PK
    string code UK
    string name_ar
    string name_en
    text description
    string department_id FK
    string active_version_id
    boolean is_active
    string created_by
    datetime created_at
    datetime updated_at
  }
  workflow_versions {
    string id PK
    string workflow_id FK
    integer version_no
    json definition
    string status
    text change_note
    string created_by
    datetime created_at
    string published_by
    datetime published_at
  }
  workflow_instances {
    string id PK
    string request_id FK
    string workflow_version_id FK
    string status
    integer current_step
    datetime started_at
    datetime completed_at
  }
  workflow_instance_stages {
    string id PK
    string instance_id FK
    string request_id FK
    integer step_index
    string stage_key
    integer iteration
    string name_ar
    string name_en
    string kind
    string parallel_group
    string status
    string assigned_user_id FK
    string assigned_unit_id FK
    datetime started_at
    datetime due_at
    datetime completed_at
    integer expected_hours
    string decision
    string decision_by
    text decision_reason
    text delay_reason
    string skip_reason
    integer escalation_level
    datetime created_at
  }
  approvals {
    string id PK
    string request_id FK
    string stage_instance_id FK
    string kind
    string decision
    string actor_id FK
    string authority_id FK
    string on_behalf_of
    text comment
    datetime created_at
  }
  workflows ||--o{ request_types : "workflow_id"
  request_types ||--o{ requests : "request_type_id"
  requests ||--o{ request_assignees : "request_id"
  requests ||--o{ request_documents : "request_id"
  requests ||--o{ request_closures : "request_id"
  requests ||--o{ comments : "request_id"
  requests ||--o{ tasks : "request_id"
  workflow_instance_stages ||--o{ tasks : "stage_instance_id"
  tasks ||--o{ task_assignees : "task_id"
  tasks ||--o{ task_dependencies : "task_id"
  tasks ||--o{ task_dependencies : "depends_on_id"
  tasks ||--o{ task_attachments : "task_id"
  tasks ||--o{ external_task_links : "task_id"
  workflows ||--o{ workflow_versions : "workflow_id"
  requests ||--o{ workflow_instances : "request_id"
  workflow_versions ||--o{ workflow_instances : "workflow_version_id"
  workflow_instances ||--o{ workflow_instance_stages : "instance_id"
  requests ||--o{ workflow_instance_stages : "request_id"
  requests ||--o{ approvals : "request_id"
  workflow_instance_stages ||--o{ approvals : "stage_instance_id"
```

## النظام والتكامل والتدقيق

```mermaid
erDiagram
  notifications {
    string id PK
    string user_id FK
    string event_type
    string title
    text body
    string link
    string entity_type
    string entity_id
    string priority
    boolean is_read
    datetime read_at
    datetime created_at
  }
  notification_preferences {
    string id PK
    string user_id FK
    string event_type
    boolean in_app
    boolean email
  }
  email_outbox {
    string id PK
    string to_address
    string subject
    text body
    string purpose
    string related_id
    string status
    integer attempts
    text last_error
    datetime next_attempt_at
    datetime sent_at
    datetime created_at
  }
  activity_events {
    string id PK
    string entity_type
    string entity_id
    string request_id
    string actor_id FK
    string action
    string summary
    json old_value
    json new_value
    text reason
    string stage_key
    string task_id
    datetime created_at
  }
  audit_logs {
    integer seq PK
    string id UK
    string actor_user_id
    string actor_label
    string action
    string target_type
    string target_id
    string result
    string ip
    string user_agent
    string session_id
    json old_values
    json new_values
    text reason
    datetime created_at
    string prev_hash
    string hash
  }
  security_events {
    string id PK
    string event_type
    string severity
    string user_id
    string ip
    json details
    string status
    string resolved_by
    datetime resolved_at
    datetime created_at
  }
  system_settings {
    string key PK
    json value
    string updated_by
    datetime updated_at
  }
  numbering_sequences {
    string id PK
    string key
    string name_ar
    string prefix
    string pattern
    integer padding
    boolean reset_yearly
    string scope_unit_id FK
    string period
    integer current_value
    boolean is_template
    string status
    datetime updated_at
  }
  webhook_subscriptions {
    string id PK
    string name
    string url
    json events
    text secret_enc
    boolean is_active
    string created_by
    datetime created_at
  }
  webhook_deliveries {
    string id PK
    string subscription_id FK
    string event_id
    string event_type
    json payload
    string status
    integer attempts
    datetime next_attempt_at
    integer last_status_code
    text last_error
    datetime delivered_at
    datetime created_at
  }
  integration_logs {
    string id PK
    string direction
    string system
    string operation
    string status
    integer http_status
    string client_id
    string idempotency_key
    text detail
    integer duration_ms
    datetime created_at
  }
  idempotency_keys {
    string id PK
    string client_key
    string key
    string request_hash
    integer status_code
    json response
    datetime created_at
  }
  integration_configs {
    string id PK
    string service UK
    string provider
    boolean is_enabled
    json settings
    string status
    datetime last_check_at
    text last_check_detail
    string updated_by
    datetime updated_at
  }
  backup_records {
    string id PK
    string file_name
    biginteger size
    string sha256
    string kind
    string status
    string started_by
    text detail
    datetime verified_at
    datetime created_at
  }
  report_schedules {
    string id PK
    string report_key
    string owner_user_id FK
    string frequency
    json filters
    boolean is_active
    datetime last_run_at
    datetime next_run_at
    datetime created_at
  }
  webhook_subscriptions ||--o{ webhook_deliveries : "subscription_id"
```

## العلاقات العابرة للوحدات (مختصر)

| من | إلى | المعنى |
|---|---|---|
| letters.document_id | documents | كل خطاب له مستند رئيسي واحد (معرّف فريد + QR) |
| letters.request_id | requests | الخطاب يُعالج عبر طلب ومسار عمل |
| request_documents | requests ↔ documents | ربط المستندات بالطلب بدور (رئيسي/مرفق/إثبات) |
| tasks.request_id / stage_instance_id | requests / workflow_instance_stages | المهام تنشأ من مراحل المسار |
| workflow_instances.workflow_version_id | workflow_versions | الطلب مثبت على إصدار المسار الذي بدأ عليه |
| approvals | requests, workflow_instance_stages, authorities | كل قرار مرتبط بصاحبه وبالسلطة الرسمية المستخدمة |
| dispatch_records → delivery_records | letters | محاولات الإرسال وإثبات الاستلام |
| archive_records.document_id | documents | الأرشفة الرسمية (منفصلة عن مجرد الرفع) |
| document_access_grants / access_requests | documents, users | الصلاحيات الصريحة والمؤقتة على مستوى المستند |
| users.employee_id | employees | فصل حساب الدخول عن سجل الموظف |
| authorities | employees / positions / org_units | السلطة الرسمية منفصلة عن الأدوار التقنية |
