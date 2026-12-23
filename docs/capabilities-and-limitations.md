# Resolve Free 21.2 compatibility

## Connecting from macOS

Open a project and grant Accessibility access to the application hosting the MCP server. The Console appears under **Workspace › Console**, **工作区 › 控制台** or **Área de trabajo › Consola de comandos**. Resolve's language setting determines the menu names.

On Free 21.1.2 and later, `setup_bridge(action="start")` tries the Console without writing to the Scripts directory. Look for `console_ready=true`, then check the open project with `get_resolve_state()`. On Windows and Linux, use the generated Lua manually or import FCPXML.

If a read loses its window or reply, the MCP server tries to reopen the Console and repeat the read once. Permission failures, timeouts, busy sessions and edits do not trigger this retry. Check for modal dialogs or a running render before using `reset_console()`. It verifies a fresh Lua reply and reports `cleared=false` if it cannot confirm that the output was cleared. If macOS blocks System Events, open the panel by hand or check Automation permission.

## What was tested

**Resolve Free 21.2.2.9** from the Mac App Store answered a read-only MCP session in Simplified Chinese. The server opened the Console from a blank project and read back the running version, project name and zero timelines. The session left the file bridge stopped. It did not exercise edits, rendering or Console reset.

[The author of upstream PR #6](https://github.com/emircbngl/davinci-resolve-mcp-free/pull/6) reported these observations on macOS with Resolve Free 21.2.1.7.

- The Console returned the version, project list and empty project state. Lua lacked `io` and `ffi`, so the file bridge could not start.
- A short synthetic video rendered an animated Fusion Blur. Other effects and sources still need individual checks.
- Clip volume controls returned false. Use Fairlight, or prepare a WAV locally. Whole-file processing cannot separate individual speakers.
- The Deliver API lacked `GetRenderSettings`. A saved preset did not restore the previous output size.

The fork tests 21.2.1 and 21.2.2 routing with simulated applications. The [live verification table](../README.md#status) and `resolve://capabilities` record separate checks against real installations.

## Before editing

- `append_clips` with no position appends after the last item on the target track. `close_gaps=true` adjusts explicitly adjacent ranges to meet the preceding item's measured end.
- `move_clips` and `ripple_shift` preview by default. Confirming saves a checkpoint before editing. On 21.1.2+, `move_clips` uses native moves with linked audio by default. Check the destination, linked items and any lost transitions.
- `ripple_shift` and older builds' `move_clips(by_seconds=...)` or `move_clips(to_seconds=...)` recreate media clips. Inspect `will_be_lost`, the source ranges and linked audio first. Grades, OFX, transitions, volume settings and keyframes can be lost. Titles and generators without media pool items block reconstruction unless you explicitly skip them. A failed native move never triggers reconstruction.
- `duplicate_title` reuses a compound clip or reconstructs basic Text+ styling on a scratch timeline. Inspect the copy for any missing effects or animation.
- `queue_render` attempts to restore the prior format and codec and resets size and frame rate to the timeline. Check `reset` and inspect Deliver before another export. Optional `cleanup_after_render=true` requires `start=true`. It removes only this call's successfully completed job. Failed, cancelled and unfinished jobs stay in the queue.
- `measure_loudness`, `prepare_dialogue_audio`, `prepare_music_audio` and `create_blurred_background` use local ffmpeg. When a job returns `status="running"`, call the same tool again with the same arguments to collect the result.

Use a scratch timeline for the first test of editing and render cleanup on a new Resolve release.
