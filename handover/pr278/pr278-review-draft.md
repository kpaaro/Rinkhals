# Review draft: rinkhals-community/Rinkhals#278 "mmu_ace: report external spool in bypass mode"

DRAFT, not posted. Verdict: **Request changes** (direction is good, scope/behavior needs work).

## Summary comment

Thanks for this. Showing the external spool in the MMU panel is a useful feature and the read-only
`_read_ext_filament()` is defensive and small. Before this can merge I'd like the following addressed.
The main points are: make it opt-in, make the panel show one external spool instead of empty ACE
gates, don't claim bypass is selectable when it isn't, and don't flip to "bypass" on a short ACE blip.

### 1. Opt-in via `[mmu_ace]` config
This changes what every user without an ACE (and every user with a temporarily disconnected ACE) sees
in Mainsail. Please gate it behind a `[mmu_ace]` option, default off, e.g.

    [mmu_ace]
    ext_spool_bypass: False

read with `config.getboolean(...)` like `auto_feed` in `MmuAceController.__init__`. With the option off,
behaviour must be byte-for-byte what it is today (`enabled`, `gate`, `tool`, `has_bypass`).

### 2. `mmu.enabled = True` unconditionally
`enabled` is how clients decide whether to show the MMU panel and it is currently tied to ACE presence.
Forcing it to `True` gives printers with no ACE an MMU panel with a placeholder "ACE 1" unit
(`_disable_ace` resets `units` to `[MmuAceUnit(0, "ACE 1")]`), and clients can no longer tell
"no ACE" from "ACE present". Only report `enabled=True` when the new option is on.

### 3. Panel layout: one external spool, not 4 empty gates + ext spool
In bypass mode the panel should expose just the single external spool. Today `get_status()` still builds
`num_gates`, `gate_status`, `gate_color`, ... from the placeholder unit, so the panel would show 4 empty
gates and then the external spool. When bypass mode is active, report a single entry (`num_gates = 1`,
one `gate_*` element built from `_read_ext_filament()`), and keep the normal multi-gate arrays when an
ACE is present. Please attach a screenshot of the Mainsail panel in both states.

### 3b. Placeholder unit is still named "ACE 1"
`_disable_ace` resets `units` to `[MmuAceUnit(0, "ACE 1")]`, so in bypass mode the panel still labels
the unit "ACE 1". When the external spool is shown, the unit (and gate/tool names) must read
"External spool" (or "Bypass"), not "ACE 1". Set the name where the bypass view is built, not by
changing the dummy used for the disconnected case, and cover it in the tests.

### 4. Bypass is reported as active but nothing implements it
(see the detailed explanation below the comments)

`_on_gcode_mmu_select` still starts with:

    if bypass == 1:
        logging.warning("MMU_SELECT BYPASS=1 not supported on ACE hardware")
        return

and nothing else in the controller handles `gate == -2`. The PR makes the status say
`gate=-2, tool=-2, has_bypass=True`, which is the Happy Hare vocabulary for "bypass selected and
available". Clients (Mainsail Happy Hare panel, Happy Hare macros, slicer-side tooling) will then offer
"Select Bypass" and treat bypass as a real mode, but:
- pressing it hits the early return above, logs a warning and changes nothing;
- `MMU_SELECT GATE=-2` / `TOOL=-2` fall through (`gate >= 0` / `tool >= 0` are false) and also do nothing;
- `MMU_LOAD`/`MMU_UNLOAD` with no gate selected return "No gate selected" (they key on `ace.gate`,
  which the PR deliberately leaves unchanged, so they act on the stale real gate, not the external spool);
- `ace.gate`/`ace.tool` keep their old internal values, so after the ACE reconnects the display
  jumps back to whatever gate was last selected, not to what the user last did.

So the UI claims a state the backend neither enters nor can leave. Please pick one:
  (a) report only the external spool *information* (name/material/color) and leave `has_bypass=False`,
      `gate/tool` untouched, or
  (b) really support it: accept `MMU_SELECT BYPASS=1` (set a bypass flag and select -2), make
      `MMU_SELECT GATE/TOOL` clear it, make `MMU_LOAD/UNLOAD` reject or no-op explicitly while in bypass,
      and make the status derive from that flag instead of `not self.ace.enabled`.
  Given that the printer feeds the external spool by itself, (b) can be a pure bookkeeping state with no
  motion commands.

### 5. Bypass is reported when the ACE is merely disconnected
(see the investigation notes below)

`not self.ace.enabled` is used as "no ACE, use the external spool". But `ace.enabled` is also cleared by
`_disable_ace()` on a transient condition: the `filament_hubs = null` subscription update ("ACE cable
disconnected at runtime"), a `filament_hub` query error at startup, or a missing object, and is only set
back to `True` when the next status rebuild sees units again. Any blip therefore flips the panel to
bypass, drops `gate/tool` to -2, and swaps the active filament to the external spool's data, and then flips
back. Also `_disable_ace()` wipes `units`, `tools` and `ttg_map`, so this is not purely cosmetic state.

Suggested handling:
- debounce / grace period: only enter bypass display after the ACE has been gone for N seconds
  (e.g. 5-10 s, configurable), cancelled if `filament_hubs` is a list again before it expires. A
  timer started in `_disable_ace` and cancelled in the re-enable branch is enough.
- derive bypass from a dedicated `ext_spool_active` signal rather than from `enabled`. GoKlipper already
  reports `filament_hub.ext_spool` / `ext_spool_status` (see docs/GOKLIPPER_ACE_GCODE_COMMANDS.md and
  docs/docs/firmware/ipc-commands.md), which says whether the external spool is the active source; that
  is a better trigger than "ACE is absent".
- never enter bypass display mid-print because of a disconnect (printing from the ACE while the cable
  blips must not show the external spool).

### 6. `/useremain/dev/ext_filament` needs documentation
This path/format isn't referenced anywhere else in the repo or docs. Please add a doc section (e.g. in
`docs/docs/firmware/` next to ipc-commands.md) with: which firmware/models write it and when, the JSON
schema (`type: str`, `color: [r,g,b]` 0-255, any other keys), what happens when the spool is removed
(file deleted vs emptied vs stale), and how it relates to `filament_hub.ext_spool`. Also state which
printer + firmware version you verified this on. Please also note that the file can be stale after the
spool is removed, so reading it unconditionally may report a spool that isn't there.

### 6b. The external Mainsail patch must be documented
The PR description mentions a separate patch for Mainsail that this feature relies on. It is not part of
this diff, so please document it in the repo (next to the Mainsail docs / this feature's page):
what the patch changes and why it's needed, where it lives (link/commit/fork), which Mainsail version it
targets, how to apply and revert it, whether Rinkhals ships it or the user installs it, and what the panel
looks like without it. State clearly that the backend change alone is not sufficient (or is, if so), and
who maintains the patch when Mainsail updates.
[NOTE TO SELF: I could not read the PR description from this session. Verify the exact wording and
fill in the patch link before posting.]

### 7. Tests are missing
`tests/test_mmu_ace.py` exists. Please add at least:
- `_read_ext_filament`: valid file, missing file, invalid JSON, non-dict JSON, wrong types, short color
  list, out-of-range values clamped, float/str components.
- `get_status()` with option off: output identical to before (`enabled`, `gate`, `tool`, `has_bypass`).
- `get_status()` with option on + ACE gone: single external spool, `has_bypass`, `gate/tool == -2`,
  `filament_*` from the file; with file missing: falls back sanely.
- ACE present: option on has no effect.
- grace period: disconnect then reconnect within the window never reports bypass; disconnect past the
  window does; reconnect leaves bypass.
- MMU_SELECT BYPASS / GATE after the chosen design in #4.

### 8. Style / housekeeping
- Comments are in German. The codebase is English-only; please translate all comments/docstrings
  (`EXT_FILAMENT_PATH` comment, `_read_ext_filament` docstring, the inline comments on `enabled/gate/tool/has_bypass`
  and the "ACE aus = Bypass aktiv" comment).
- Drop the unrelated blank-line removals (they are also what conflicts with #273 now) and the double blank
  line after `_read_ext_filament`.
- Rebase onto `develop`; there's one textual conflict in `mmu_ace.py` near the dryer code from #273.
- `has_bypass` is set in two places (`get_status` and the unit/config status); keep them from drifting by
  using one helper.

### 9. Spoolman
Fine to leave out of scope: Spoolman for the external spool is manual or via the documented `M555 S=<id>`
macro (docs/docs/guides/spoolman-support.md). Please mention that in the docs for this feature so users
aren't surprised that the external spool has no `spool_id` in the panel.

---

## Detailed explanation: "Bypass is reported as active, but nothing implements it"

In Happy Hare terms, "bypass" is a selectable position (`gate = -2`) meaning filament comes from outside
the MMU, with `has_bypass` saying the machine supports it. A client sees `gate=-2` and `has_bypass=true` and
assumes (1) the user can select it with `MMU_SELECT BYPASS=1`, and (2) the controller is tracking it.

In this controller:
1. `_on_gcode_mmu_select` rejects `BYPASS=1` outright and returns before touching state.
2. Gate/tool selection only handles `>= 0`, so `-2` is never a valid input either.
3. The controller's real state (`ace.gate`, `ace.tool`, `filament.pos`, `loaded_gate`) is untouched; the PR
   only rewrites the values in the status *output* (`gate = -2 if not enabled else ace.gate`).
4. Load/unload/feed logic keys off `ace.gate`, so they ignore "bypass".

Result: the panel presents bypass as selected and selectable, but (a) a user pressing Select Bypass
gets a warning in the log and no change, (b) the displayed state is a pure function of "ACE
connected", not of anything the user chose, (c) other consumers that read `mmu.gate` (macros,
slicer integration, Spoolman auto-match) see -2 while the controller internally still believes in an old gate.
The status and the behavior disagree. Either don't report bypass, or make bypass a real, entered/left state.

## Investigation notes (ACE disconnect / grace period)

Facts from `mmu_ace.py` as of the PR:
- `_disable_ace(reason)` sets `ace.enabled=False` and resets `units/tools/ttg_map` (line ~691).
- Callers: startup query failures (~899-927, 961-988), and at runtime when the subscription delivers
  `filament_hubs = null` ("ACE cable disconnected", ~1059).
- Re-enable is implicit: the next rebuild with `ace.units` non-empty sets `enabled=True` (~1366).
- So `enabled` toggles on every GoKlipper hiccup (reconnects, hub reset, cable jiggle) and there is no
  timer in between.

Options to handle blips:
1. **Grace timer (recommended minimum).** Start an asyncio timer in `_disable_ace`; only set an
   `ext_bypass_active` flag when it fires; cancel on re-enable. Window 5-10 s, config option
   (`ext_spool_grace`). Cheap, local, no new inputs.
2. **Use the firmware's own ext spool signal.** `filament_hub.ext_spool` / `ext_spool_status` already
   exist in the IPC payload. Trigger bypass display from that instead of from `enabled`, so "ACE gone" and
   "external spool in use" are different things. Needs a real-printer check of when `ext_spool` flips.
3. **Combine 1+2 and gate on print state.** While printing, never enter bypass display from a disconnect;
   only outside of prints, or only if the print itself uses the external spool.
4. **Hysteresis on exit too.** Hold bypass for a few seconds after ACE return, to avoid ping-pong
   during a flapping cable.
5. **Don't touch the existing `enabled` semantics.** Keep `enabled` = ACE connectivity internally and add a
   separate `ext_bypass_active` flag that the status layer reads.

To verify with hardware before choosing: the exact payload when ACE is unplugged vs. hub reset, whether
`ext_spool` is true when the printer is using the external spool with an ACE present, and what
`/useremain/dev/ext_filament` contains after the spool is removed.
