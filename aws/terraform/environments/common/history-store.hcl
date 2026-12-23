# History table and its key. No dependency on any other unit.
terraform {
  source = "${get_repo_root()}/aws/terraform//components/history-store"
}
