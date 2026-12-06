# Architecture (diagrams)

Two pictures of how the engine is put together: what runs where and which boundary protects
what, and how a task goes to an agent in a sandbox and comes back. The requirements
(`docs/requirements/`, threat model in its README section 0) are the source of truth; these
diagrams only summarize them. GitHub renders the Mermaid blocks; elsewhere read them as text.

## 1. Components and trust boundaries

Solid arrows: data or commands; dotted arrows: blocked. One sandbox is shown (`NAME`); every
sandbox has its own copy of everything inside the dashed "sandbox NAME" box and its own host
units. The task container is one for all sandboxes.

```mermaid
flowchart LR
    subgraph HOST["Host (trusted): your user, no root needed"]
        direction TB
        user(["You"])
        hagent["Host agent<br/>(Claude Code + hooks:<br/>task-hook, edit-scope-hook)"]
        cli["agnt-snbx CLI<br/>(~/.agnt-snbx = installed copy<br/>of the engine, M-2)"]
        repo[("REPO<br/>project git repo<br/>(never mounted)")]
        gate["Gate daemon<br/>agnt-snbx-NAME-sudo-gate<br/>(systemd --user unit)"]
        weston["Weston + pipewire-pulse<br/>per sandbox<br/>(profile display only)"]
        out[("sandbox-out/<br/>files and agent answers")]
        user -- "decides sudo<br/>(4-letter code)" --> gate
        user -- "review, merge,<br/>./install.sh" --> repo
        hagent -- "allowed by the hook:<br/>agent run, fetch" --> cli
        hagent -. "any other podman /<br/>agnt-snbx: asks you" .-> cli
    end

    subgraph SBX["Sandbox NAME (untrusted inside)"]
        direction TB
        subgraph NG["netguard container<br/>(owns the network namespace, iptables)"]
            fw{{"internet: open<br/>host, LAN, gateway: dropped"}}
        end
        subgraph DEV["dev container agnt-snbx-NAME-dev<br/>(rootless: its root is a subuid)"]
            agent["Agents<br/>(Claude Code / OpenCode,<br/>one agent per sandbox)"]
            work[("/work volume<br/>/work/main, /work/trees/TOPIC")]
            home[("/home/dev volume<br/>logins, configs")]
            vnc["Xvfb (profile headless):<br/>a screen without a viewer"]
        end
    end

    subgraph TASK["Task container agnt-snbx-task (untrusted, engine-wide)"]
        tw[("own /work, own home,<br/>own netguard")]
    end

    internet((Internet:<br/>model APIs,<br/>packages, docs))

    cli -- "push: git over<br/>podman exec" --> work
    work -- "fetch: branches into<br/>sandbox-NAME/*, checked<br/>(X-8, HOST CODE, fsck)" --> repo
    cli -- "put-files / pull-files<br/>(copies, no mounts)" --> work
    work -- "pull-files, agent answers" --> out
    agent -- "sudo = a request file<br/>(XDG_RUNTIME_DIR bind:<br/>requests rw, answers ro)" --> gate
    gate -- "allow / deny" --> agent
    weston -- "Wayland + sound sockets<br/>(read-only binds)" --> agent
    agent --> fw
    fw --> internet
    fw -. "dropped" .-> HOST
    hagent -- "sandbox-task run/put/pull<br/>(risky work of the host agent)" --> tw
```

What protects what (details: threat model, `boundary.md`):

| Boundary | Protects | Against |
|---|---|---|
| Copy instead of mount (push/fetch/put/pull) | the host files and REPO | an agent changing what you later run |
| netguard (iptables in its own container) | the host and the LAN | an agent reaching host services or the network |
| rootless container, no engine socket, no host secrets | the host user | root inside the container |
| gate (`MODE=strict` only, G-21) | root inside the container | an unapproved privileged command |
| review of returned code (`fetch` checks, `HOST CODE`) | the host, after merge | harmful code coming back |
| hooks of the host agent | your attention | accidental host commands (speed bumps, not a boundary) |

## 2. Delegating a task (D-7) and taking the result back

```mermaid
sequenceDiagram
    autonumber
    actor You
    participant H as Host agent
    participant C as agnt-snbx (host)
    participant A as Agent in the sandbox
    participant R as Answer reader (Read only)
    participant G as REPO on the host
    You->>H: a task
    H->>C: agnt-snbx agent run TOPIC 'TASK'
    C->>A: claude -p (or the sandbox's agent) in /work/trees/TOPIC, branch agent/TOPIC
    A-->>A: works, commits (internet open, host closed)
    A-->>C: answer text (untrusted)
    C-->>H: exit code, commit count, answer file name only
    H->>R: summarize sandbox-out/agent-TOPIC-*.txt
    R-->>H: summary + injection attempts, if any
    H->>C: agnt-snbx fetch
    C->>G: branches into sandbox-NAME/* (fsck, hidden characters, review list, HOST CODE)
    C-->>H: counts and warnings only; the report (agent text) to sandbox-out/fetch-*.txt
    H->>R: summarize the fetch report
    H->>You: summary, diff, warnings
    You->>G: review, merge
    Note over You,G: engine repo only: ./install.sh after the review,<br/>then agnt-snbx up - nothing reaches the host before that (M-2)
```
