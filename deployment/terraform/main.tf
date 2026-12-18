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

locals {
  bootstrap_services = [
    "serviceusage.googleapis.com",
    "cloudresourcemanager.googleapis.com",
  ]

  required_apis = [
    "aiplatform.googleapis.com",
    "run.googleapis.com",
    "sqladmin.googleapis.com",
    "secretmanager.googleapis.com",
    "cloudtrace.googleapis.com",
    "dlp.googleapis.com",
    "logging.googleapis.com",
    "telemetry.googleapis.com",
    "iam.googleapis.com",
    "cloudbuild.googleapis.com",
  ]

  least_privilege_sa_roles = [
    "roles/aiplatform.user",
    "roles/cloudsql.client",
    "roles/secretmanager.secretAccessor",
    "roles/cloudtrace.agent",
    "roles/dlp.user",
    "roles/logging.logWriter",
    "roles/serviceusage.serviceUsageConsumer",
  ]
}

resource "google_project_service" "bootstrap" {
  provider           = google.api_bootstrap
  for_each           = toset(local.bootstrap_services)
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_project_service" "apis" {
  for_each           = toset(local.required_apis)
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
  depends_on         = [google_project_service.bootstrap]
}

# Dedicated runtime Service Account (zero google_service_account_key resources:
# authentication relies exclusively on Cloud Run identity & Workload Identity).
resource "google_service_account" "agent_runtime_sa" {
  project      = var.project_id
  account_id   = "${var.project_name}-app"
  display_name = "${var.project_name} Least-Privilege Runtime SA"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "agent_runtime_roles" {
  for_each = toset(local.least_privilege_sa_roles)
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.agent_runtime_sa.email}"
}

# Ephemeral password so plaintext credentials are never stored in Terraform state.
ephemeral "random_password" "db_password" {
  length           = 20
  special          = true
  override_special = "!#$%&*()-_=+[]{}<>:?"
}

resource "google_sql_database_instance" "session_db" {
  project             = var.project_id
  name                = "${var.project_name}-db"
  database_version    = "POSTGRES_15"
  region              = var.region
  deletion_protection = false

  settings {
    tier = "db-custom-1-3840"

    database_flags {
      name  = "cloudsql.iam_authentication"
      value = "on"
    }

    ip_configuration {
      ssl_mode = "ENCRYPTED_ONLY"
    }
  }

  depends_on = [google_project_service.apis]
}

resource "google_sql_database" "sessions" {
  project  = var.project_id
  name     = var.project_name
  instance = google_sql_database_instance.session_db.name
}

resource "google_sql_user" "agent_db_user" {
  project             = var.project_id
  name                = var.project_name
  instance            = google_sql_database_instance.session_db.name
  password_wo         = ephemeral.random_password.db_password.result
  password_wo_version = 1
}

resource "google_secret_manager_secret" "db_password" {
  project   = var.project_id
  secret_id = "${var.project_name}-db-password"

  replication {
    auto {}
  }

  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "db_password" {
  secret                 = google_secret_manager_secret.db_password.id
  secret_data_wo         = ephemeral.random_password.db_password.result
  secret_data_wo_version = 1
}

resource "google_secret_manager_secret_iam_member" "agent_db_secret_access" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.db_password.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.agent_runtime_sa.email}"
}

# Cloud Run v2 Agent Service:
# - Locked down ingress (INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER by default)
# - Zero allUsers / allAuthenticatedUsers IAM invoker bindings
resource "google_cloud_run_v2_service" "agent_service" {
  provider            = google-beta
  project             = var.project_id
  name                = var.project_name
  location            = var.region
  deletion_protection = false
  ingress             = var.cloud_run_ingress

  template {
    service_account                  = google_service_account.agent_runtime_sa.email
    max_instance_request_concurrency = 8
    session_affinity                 = true

    scaling {
      min_instance_count = 0
      max_instance_count = 5
    }

    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.session_db.connection_name]
      }
    }

    containers {
      image = "us-docker.pkg.dev/cloudrun/container/hello"

      resources {
        limits = {
          cpu    = "1"
          memory = "2Gi"
        }
      }

      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }

      env {
        name  = "GOOGLE_GENAI_USE_ENTERPRISE"
        value = "true"
      }

      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }

      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.google_cloud_location
      }

      env {
        name  = "FAST_MODEL"
        value = var.fast_model
      }

      env {
        name  = "REASONING_MODEL"
        value = var.reasoning_model
      }

      env {
        name  = "INSTANCE_CONNECTION_NAME"
        value = google_sql_database_instance.session_db.connection_name
      }

      env {
        name  = "DB_NAME"
        value = google_sql_database.sessions.name
      }

      env {
        name  = "DB_USER"
        value = google_sql_user.agent_db_user.name
      }

      env {
        name = "DB_PASS"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.db_password.secret_id
            version = "latest"
          }
        }
      }

      env {
        name  = "USE_SECRET_MANAGER"
        value = "true"
      }

      env {
        name  = "USE_CLOUD_DLP"
        value = "true"
      }

      env {
        name  = "USE_CLOUD_TRACE"
        value = "true"
      }
    }
  }

  lifecycle {
    ignore_changes = [
      template[0].containers[0].image,
    ]
  }

  depends_on = [
    google_project_service.apis,
    google_sql_user.agent_db_user,
    google_secret_manager_secret_version.db_password,
    google_secret_manager_secret_iam_member.agent_db_secret_access,
  ]
}
