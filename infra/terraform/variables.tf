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