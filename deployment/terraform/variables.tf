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

variable "project_id" {
  type        = string
  description = "Google Cloud Project ID (override at deploy time; never commit real project IDs)."
  default     = "your-gcp-project-id"
}

variable "project_name" {
  type        = string
  description = "Base name for Cloud Run, Cloud SQL, and Secret Manager resources."
  default     = "novamart-refund-agent"
}

variable "region" {
  type        = string
  description = "Google Cloud region for Cloud Run and Cloud SQL."
  default     = "us-central1"
}

variable "google_cloud_location" {
  type        = string
  description = "Vertex AI Gemini endpoint location ('global' for Gemini 3.x models)."
  default     = "global"
}

variable "fast_model" {
  type        = string
  description = "Flash-tier Gemini model ID for triage, execution, and compaction."
  default     = "gemini-3.8-flash"
}

variable "reasoning_model" {
  type        = string
  description = "Pro-tier Gemini model ID for PolicyAnalystAgent structured reasoning."
  default     = "gemini-3.1-pro-preview"
}

variable "cloud_run_ingress" {
  type        = string
  description = "Strict Cloud Run ingress policy (defaults to internal + load balancer; never public allUsers)."
  default     = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
}
