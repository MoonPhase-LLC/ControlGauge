# Manual UI Acceptance Checklist — Sprints 5 + 6 (consolidated)

Status: **OPEN — operator-gated** (owner action). Consolidated 2026-12-03 under the S8-11
owner directive §7 from the standing open items in `docs/planning/BATCH_JOBS.md` (Sprint 5
S5-xx limitations, Sprint 6 S6-07/S6-08 limitation records). Every prior automated gate for
these sprints is green; what remains is the human run **from the built app** (not `tauri dev`).

## Pre-flight (record before starting)

- [ ] Build under test: AppImage / Windows package path + version ____________
- [ ] Machine + date: ____________ (Windows machine run preferred — Windows-first product;
      a Linux AppImage run is acceptable evidence for the Linux half)
- [ ] Fresh data directory (or note the existing one): ____________

## A. Service lifecycle (Sprint 5 core run: import -> download -> start -> health -> stop)

- [ ] **A1 Launch + identity handshake** — start the built app; the Python service spawns as a
      child, startup identity verification passes (D-009/D-018), no credential prompts, UI
      reaches a ready state.
- [ ] **A2 Local model import** — import a local model file; registered with real sha256;
      duplicate import refused; wrong-size/digest file rejected fail-closed.
- [ ] **A3 Catalog download** — start a catalog download (Qwen2.5 1.5B is the small fast pin):
      approval dialog shows repository URL + expected sha256 BEFORE any byte flows; progress
      shows per-file byte counts (no speed/ETA in V0.1 — known limitation).
- [ ] **A4 Download resume + gates** — interrupt a download mid-flight; restart; the `.part`
      file resumes via Range requests. Corrupt the `.part` (flip bytes) and confirm the
      size+digest gates reject BEFORE `os.replace` (original file untouched).
- [ ] **A5 Start / ready** — start the model; child launches with per-launch credentials
      (argv-free, D-017); UI reaches ready.
- [ ] **A6 Health** — run the health check from the UI (loops through the service's
      authenticated `/health` path); shows healthy.
- [ ] **A7 Stop** — stop the model; child exits cleanly; the pinned connection is torn down;
      the port is released (relaunch works).

## B. Hardware detection (Sprint 6)

- [ ] **B1 Real detection** — cold `GET /hardware` through the UI on the owner machine: real
      GPU/CPU/RAM detection (no fixture data). Linux half was demonstrated on the dev box
      (S6-08); the **Windows half (DXGI + GlobalMemoryStatusEx) is the owner-gated half**.
- [ ] **B2 Tier feasibility** — model recommendations render honest feasible/recommended
      verdicts for the detected hardware, including the no-ceiling property against the
      288 GB enterprise target (unknown != infeasible; no auto-promotion).

## C. Model catalog + downloads (Sprint 6)

- [ ] **C1 Catalog browsing** — tiers render as fixed frontend labels; verdict badges display;
      curated entries show their validated pins.
- [ ] **C2 Download approval gate** — downloads require the approval POST; dialog displays the
      repository URL as inert text (no click-through network egress — known V0.1 limitation).
- [ ] **C3 Endpoint attach/detach** — register a loopback external endpoint (no credential
      storage); attach to a role; attach a second endpoint while one occupies the role and
      confirm the documented stop-then-attach switch (UI shows only the occupant's Stop after
      the switch); duplicate endpoint registration is refused.
- [ ] **C4 URL import** — import-by-URL with `expected_sha256` set (verifies) and with
      `acknowledge_unverified` (records the honest unverified state); XOR behavior enforced
      (both or neither refused).

## Evidence recording

For each checked item, note date + build + pass/fail (+ screenshot where useful) directly in
this file or in the session notes; failures go to `docs/planning/BATCH_JOBS.md` fix-forward
per the §7 loop. When all boxes are checked on a Windows machine, this file's status flips to
CLOSED with the owner's date — that closes the last standing Sprint 5/6 acceptance debt.
