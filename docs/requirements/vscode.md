# VS Code (V-*)

Part of the environment requirements; general part (goal, threat model, risks) -- [README.md](README.md).

| Status | ID | Requirement |
|--------|----|------------|
| [x] | V-1 | Connection -- **"Attach to Running Container"** to `agnt-snbx-NAME-dev` (VS Code does not call compose and does not recreate the container). Connection settings -- an attached config by container name (`remoteUser: dev`, `workspaceFolder: /work`, extensions, settings), which `sandbox.sh code` puts into `~/.config/agnt-snbx-vscode/sandboxes/NAME/User/globalStorage/ms-vscode-remote.remote-containers/nameConfigs/agnt-snbx-NAME-dev.json` **[to verify]**. The Dev Containers extension is installed into the `--extensions-dir` of a separate instance.  |
| [x] | V-2 | VS Code is a trusted channel (`README.md`). We do not build protective measures inside VS Code.  |
| [ ] | V-3 | **The main work scenario** -- VS Code inside the container (`sandbox.sh code`): editing, terminals and parallel running of agents happen there too. The second full-fledged scenario -- **orchestration from the host** (D-7). `sandbox.sh shell` (tmux) -- fallback. The README must show the VS Code scenario first. User's decision 2026-11-30. **Left:** README Scenarios: VS Code inside the container as the first row; orchestration from the host as the second. **After:** D-7. |
