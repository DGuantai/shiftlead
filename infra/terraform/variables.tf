variable "location" {
  description = "Azure region for every resource in this stack."
  type        = string
}

variable "environment" {
  description = "Short environment name, used in resource names and tags."
  type        = string
  default     = "dev"
}

variable "db_password_version" {
  description = "Bump to rotate the Postgres password (and the DATABASE_URL secret) on the next apply."
  type        = number
  default     = 1
}

variable "image_tag" {
  description = "Commit SHA whose images CI pushed to GHCR (full 40 characters)."
  type        = string

  validation {
    condition     = can(regex("^[0-9a-f]{40}$", var.image_tag))
    error_message = "image_tag must be a full 40-character commit SHA, for example from `git rev-parse HEAD`."
  }
}