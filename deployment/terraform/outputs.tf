# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

output "cloud_run_service_name" {
  description = "Deployed Cloud Run v2 service name."
  value       = google_cloud_run_v2_service.agent_service.name
}

output "cloud_run_service_uri" {
  description = "Authenticated Cloud Run service URI."
  value       = google_cloud_run_v2_service.agent_service.uri
}

output "cloud_sql_connection_name" {
  description = "Cloud SQL PostgreSQL instance connection name for ADK sessions."
  value       = google_sql_database_instance.session_db.connection_name
}

output "runtime_service_account_email" {
  description = "Least-privilege runtime Service Account email."
  value       = google_service_account.agent_runtime_sa.email
}
