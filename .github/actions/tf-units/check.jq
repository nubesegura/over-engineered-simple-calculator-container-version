# Plan check (design 7.5) over `terraform show -json <plan>`: one line per change with action, address and type only.
# A line starts with BLOCKED for a delete, a replacement or a forget; the replacement of an ECS task definition passes.
# In a destroy plan (--argjson destroy true) it is the other way round: only a delete is allowed.
if (.format_version | type) != "string" then error("not a plan") else . end
| (.resource_changes // [])[]
| .change.actions as $a
| select($a != ["no-op"] and $a != ["read"])
| (.type == "aws_ecs_task_definition" and ($a == ["delete", "create"] or $a == ["create", "delete"])) as $revision
| (if $ARGS.named.destroy then $a != ["delete"]
   else ($a | index("delete") != null or index("forget") != null) and ($revision | not) end) as $blocked
| (if $blocked then "BLOCKED " else "" end)
  + "\($a | join("+")) \(.address) \(.type)"
