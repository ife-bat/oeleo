# Let standard users START the oeleo\Run task (the status page's "Run now"),
# without letting them change it. The task keeps running as SYSTEM with the
# settings only administrators can edit.
$ErrorActionPreference = "Stop"
$service = New-Object -ComObject Schedule.Service
$service.Connect()
$task = $service.GetFolder("\oeleo").GetTask("Run")
$dacl = $task.GetSecurityDescriptor(4)   # 4 = DACL only
$ace = "(A;;GRGX;;;BU)"                  # BUILTIN\Users: read + execute (run)
if ($dacl -notlike "*$ace*") {
    $task.SetSecurityDescriptor($dacl + $ace, 0)
}
