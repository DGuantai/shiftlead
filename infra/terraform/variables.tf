variable "location" {
  description = "Azure region for every resource in this stack."
  type        = string
}

variable "environment" {
  description = "Short environment name, used in resource names and tags."
  type        = string
  default     = "dev"
}