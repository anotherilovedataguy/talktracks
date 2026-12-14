terraform {
  required_version = ">= 1.6"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
  # Configure a remote backend (a GCS bucket you create) before first use, for example:
  #   terraform init -backend-config="bucket=<your-state-bucket>"
  # State never contains secret values: this configuration creates secret containers only.
  backend "gcs" {
    prefix = "talktrack"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}
