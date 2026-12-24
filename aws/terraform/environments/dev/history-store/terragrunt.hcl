include "root" {
  path = find_in_parent_folders("root.hcl")
}

include "common" {
  path = "${dirname(find_in_parent_folders("root.hcl"))}/common/history-store.hcl"
}

# The table holds data: Terragrunt refuses destroy and plan -destroy of this unit.
prevent_destroy = true
