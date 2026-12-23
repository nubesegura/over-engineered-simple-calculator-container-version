# Plan check (design 7.5) over `terraform show -json <plan>`: one line per change with action, address and type only.
# A line starts with BLOCKED for a delete, a replacement or a forget; the replacement of an ECS task definition passes.
if (.format_version | type) != "string" then error("not a plan") else . end
| (.resource_changes // [])[]
| .change.actions as $a
| select($a != ["no-op"] and $a != ["read"])
| (.type == "aws_ecs_task_definition" and ($a == ["delete", "create"] or $a == ["create", "delete"])) as $revision
| (if ($a | index("delete") != null or index("forget") != null) and ($revision | not) then "BLOCKED " else "" end)
  + "\($a | join("+")) \(.address) \(.type)"
