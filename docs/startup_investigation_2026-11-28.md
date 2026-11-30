# Startup investigation — 2026-11-28

## Question

Find a substantially less awkward, Windows-first way to start the complete
Sirena experience (including the Telegram worker) without weakening the
existing localhost-first and source-media-safety boundaries.

## Observed state

### Verified facts

1. Sirena already has three supported launch entry points:
   `Start-Sirena.cmd` from the repository, `sirena` from any terminal after
   current-user PATH installation, and an opt-in desktop shortcut installer.
   The README documents each ([README.md](../README.md), lines 31–53 and
   102–126). The `sirena` command is currently available and resolves to this
   repository's `sirena.cmd`; no `Sirena.lnk` currently exists on the desktop.

2. The normal launcher is careful and functional. It validates the virtual
   environment and built frontend before launch; checks a health endpoint;
   starts Uvicorn hidden; records stdout/stderr in `data/logs`; waits for
   readiness for up to 30 seconds; and opens the browser only after success
   ([Start-Sirena.ps1](../Start-Sirena.ps1), lines 1–24 and 262–382). Its
   static syntax/safety test passed on this machine on 2026-11-28.

3. Database migrations and a durability snapshot happen in FastAPI's lifespan
   on every real server start, before the Telegram worker starts
   ([backend/app/main.py](../backend/app/main.py), lines 1086–1099). Thus the
   README's statement that the launcher applies migrations is accurate, though
   the work is owned by the app startup rather than a separate launcher command.

4. The launcher supports `-NoBrowser`, which starts a background-capable
   process without opening a tab ([Start-Sirena.ps1](../Start-Sirena.ps1),
   lines 371–382). It binds to localhost by default and keeps the launching
   console responsible for the child; when that console exits, its `finally`
   block stops the listener (lines 380–390). This is correct for interactive
   use, but makes the console appear to be part of the required experience.

5. The present server is a manually launched, healthy Uvicorn process on
   `127.0.0.1:8000`, not the process recorded by the existing project marker.
   The marker's November 18 launcher/listener PIDs no longer exist, while the
   current listener has a different PID. Running
   `Start-Sirena.ps1 -NoBrowser` safely reported “already healthy” and did not
   disturb that server. This is intentional: compatible healthy instances are
   reused, whereas the marker is required only before terminating an
   API-incompatible listener ([Start-Sirena.ps1](../Start-Sirena.ps1),
   lines 271–300).

6. The Telegram worker is started inside the same application lifespan only
   when Telegram configuration is present, and is stopped on app shutdown
   ([backend/app/main.py](../backend/app/main.py), lines 1093–1100). There is
   no separate always-on bot service.

7. The existing plan already identifies actual shortcut execution confirmation,
   status/tray behavior, and optional packaging as unfinished—not missing
   server-launch plumbing ([docs/MASTER_PLAN.md](MASTER_PLAN.md), lines
   319–328 and 386–391).

### Root cause of the awkward experience

The difficulty is not that Sirena lacks a launcher. It has several, but none is
the obvious persistent “start it for the day” affordance. The current active
server was started with a development-style Uvicorn command, which bypasses
the normal process marker and leaves a stale marker behind. The desktop shortcut
is not installed, and the documented `sirena` command is easy to miss. Because
the official launcher retains the console to own the server process, users can
reasonably conclude that a terminal must remain open—even though normal use
only needs one deliberately managed background host.

### Reproduction after the Telegram/audio update — 2026-11-29

The official launcher failed during a real restart even though the updated
server itself was healthy. It spawned the project venv's Python process, did not
observe a healthy listener within its launch path, and entered cleanup. Its
`taskkill /T /F` call returned `Access denied`; cleanup then threw and left the
new Python process alive without a port-8000 listener. Stopping that exact newly
spawned process with PowerShell `Stop-Process` succeeded. Starting the same
Uvicorn application directly then completed startup, applied the migrations,
reported health API revision 2, and brought the Telegram worker and 09:00 daily
scheduler to `running`.

This is stronger evidence than the earlier stale-marker hypothesis: the
launcher cleanup path is itself brittle in this Windows execution environment.
A repair should retain the exact-process ownership checks but add a reviewed
fallback when `taskkill` cannot terminate a process the launcher just created,
then verify that no Python child or listener remains. The longer-term per-user
scheduled-task design should not be built on the launcher until this cleanup
case has a regression test.

## Recommended design, ranked

### 1. Make an opt-in **“Keep Sirena running while I am logged in”** setup

This is the best fit for Daily 10 and Telegram: install a per-user Windows Task
Scheduler task that runs at logon, waits briefly for the desktop, and executes
the existing launcher with `-NoBrowser`. Configure the task to restart on an
unexpected nonzero exit. Its purpose is explicit: keep the local catalog and
Telegram worker available while the PC is on and the user is logged in.

The existing `sirena` command then becomes the normal “Open Sirena” command:
it reuses the healthy process and opens a browser, so it should finish quickly.
The same can be represented by a desktop shortcut called **Open Sirena**.

Why this is preferable to immediately building an `.exe` or tray application:
it reuses the reviewed launcher, preserves project-local logs and migration
behavior, makes no firewall/network changes, requires no packaging toolchain,
and directly solves the bot's lifecycle.

Important guardrails:

- The install/remove operation must be explicit and current-user only. Do not
  create a machine-wide service, request an administrator password, or run when
  no user is logged in.
- Run the task with the existing user's profile so it can read the ignored local
  `.env`; never put the Telegram token in the task XML, command line, logs, or
  registry.
- The task action should use an absolute project path and `-NoBrowser`; startup
  failures remain in `data/logs` and should surface through a small status
  command/UI rather than a hidden console.
- A compatible server launched outside the task is intentionally reused by the
  current launcher. The task will therefore not supervise that foreign process.
  The installer/status UI should label it “running, unmanaged” instead of
  killing it. A full machine-restart acceptance test eliminates this state.

### 2. Complete the one-click path immediately

Run the already-present shortcut installer once, verify double-click behavior,
and name/describe the shortcut as **Open Sirena**. Keep the terminal visible
for this first phase so a startup error is observable; do not hide failures.
The optional `sirena` command is already installed and is the fastest current
terminal path.

### 3. Add a small status/control surface after autostart is proven

Expose: running/stopped, local URL, Telegram worker status, most recent log,
and “open browser”/“stop managed host.” This can be a compact tray application
or a settings card. It is useful only after the launch model is stable; a tray
app should not become a second process manager competing with the scheduler.

### 4. Defer executable packaging

Packaging can improve first-run distribution but does not itself solve
background lifetime, task ownership, logs, automatic restarts, or Telegram
availability. Reassess after real daily use of the task/shortcut path.

## Suggested implementation slices

1. Document `sirena` as the ordinary open command and install/verify the
   desktop shortcut. Record the exact behavior on a real double-click.
2. Add an explicit `Install-SirenaAutostart` / `Remove-SirenaAutostart` pair
   that creates only the reviewed per-user logon task. Add an inspect/status
   command; never create it silently during repair or normal app launch.
3. Add a UI Settings card showing managed/unmanaged process status and Telegram
   worker state, with copyable recovery instructions and a direct log location.
4. Only then decide whether a tray process supplies enough additional value.

## Acceptance / verification plan

- Fresh boot or clean logon: task starts one listener on localhost, migrations
  complete, and Telegram worker reaches its first successful poll.
- `sirena` and the desktop shortcut open the browser without creating a second
  listener; repeated invocations remain idempotent.
- Stop the managed listener: task restart policy restores service and records
  an actionable log entry. A port occupied by an unrelated process must still
  fail safely without terminating it.
- Disable/remove the task: no background process starts on the following logon,
  and no task XML, command history, or log contains the Telegram token.
- Confirm source-library mtimes/hashes are unchanged throughout.
- Exercise a deliberate server upgrade and a stale PID marker; ensure the
  existing ownership checks remain intact.

## Non-goals for this change

- Public Internet exposure, automatic firewall rules, router changes, Windows
  service installation, or audio/media-source changes.
- Changing the Telegram bot's privacy model or putting credentials outside the
  existing ignored local configuration.

## Live launcher findings — 2026-11-29

Two normal-user Windows behaviors were reproduced against the real server:

1. `taskkill /T /F` can return `Access denied` for the venv launch process. The
   cleanup path now falls back only to the exact `Process` object returned by
   this launcher's `Start-Process`; it never treats a discovered port owner as
   permission to terminate that process. The regression test exercises this
   branch with a harmless worker and confirms it exits.
2. `Get-NetTCPConnection -State Listen -LocalPort 8000` can itself raise a CIM
   `Access denied` error for this non-admin user. During the live test Sirena had
   already answered its revision-2 health request, while `netstat -ano -p tcp`
   correctly showed the loopback listener and PID. The launcher failed closed,
   cleaned up its launch process, and left no listener behind.

The second result means a time-only retry is insufficient. The launcher now falls
back to read-only `netstat -ano -p tcp` parsing, accepts only exact port-8000 TCP
`LISTENING` rows, and preserves multiple-PID results as untrusted ambiguity. It
then applies the existing project marker plus process start-time validation; a
discovered port owner alone never grants termination authority.

A second live test passed: the ordinary `Start-Sirena.ps1 -NoBrowser` path
reported ready, kept the process alive, wrote distinct venv-launcher and listener
identities to the project-local PID marker, and served revision-2 health from the
recorded listener. Static/regression launcher tests also pass. This removes the
launcher blocker; explicit current-user autostart installation remains a separate
future slice rather than an implicit side effect of this repair.

## Managed terminal controls - 2026-11-29

The ordinary `sirena` command now delegates to `Manage-Sirena.ps1` and accepts
`start`, `status`, and `stop` (with bare `sirena` remaining `start`). Status is
explicit about `running (managed)`, `running (unmanaged)`, or stopped/stale
marker state. Stop validates the project root, listener PID, listener process
start time, and a single current port-8000 owner before stopping the exact
validated `Process` object. A healthy listener with no valid project marker is
reported as unmanaged and is never stopped. This remains current-user and
administrator-free; it creates no service, task, firewall rule, or network
exposure.

The command surface manages Sirena only. It does not alter Codex sandbox/network
policy, account authority, or external-service permissions. The script test
parses the manager, asserts it cannot use PID-only/taskkill termination, and
runs its observational `status` command in a child PowerShell host.
