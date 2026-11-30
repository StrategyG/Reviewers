# Phase 14 / W17 — Visual Storyboard & Start/End Keyframe Editor

**Roadmap status:** FORMALLY ADOPTED / PLANNED / NOT IMPLEMENTED  
**Product area:** Visual Storyboard Editor  
**Related workstreams:** W3 Document Factory, W5 Asset/Storage, W7 Continuity, W8 Independent QC, W9 Revision/Repair, W10 Assembly/Release, W11 MCP/Integrations, W12 Security/Governance, Phase 4 Generation Engine, W13 Operations.

This workstream adds a visual editor in which a user can arrange a story into ordered scenes/clips and create, attach, inspect, display, replace, review and approve a Start Keyframe and an End Keyframe for every clip. The editor is a first-class product feature, not merely a prompt template or static documentation export.

## 1. Product outcome

A user must be able to:
1. Create a storyboard sequence and organize it into scenes and clips.
2. Arrange clips in narrative/playback order using explicit ordering controls.
3. Open a clip and see its Start Keyframe and End Keyframe as two visible image panels side by side.
4. Import or attach image assets to either endpoint, preview them at useful sizes, replace them, and inspect their metadata.
5. See which clips have a missing start frame, missing end frame, complete pair, pending review, approved pair or stale pair.
6. Keep the pair connected to the clip's script/description, action, camera direction, duration, transition and generation prompts.
7. Review continuity from the previous clip's end frame to the next clip's start frame.
8. Save versioned changes and export the ordered storyboard with exact asset references and integrity metadata.

The initial release is an asset-arrangement and review editor. It must work with imported or already available images without requiring an image-generation provider. AI image generation, automatic interpolation, video rendering and lip-sync are separate integrations and must not be implied by the editor baseline.

## 2. Primary editor experience

### A. Storyboard workspace
- Project/sequence selector and storyboard title.
- Scene list with scene order, scene title and scene-level notes.
- Clip timeline/strip with explicit ordering, clip ID, label, duration and keyframe-pair completeness.
- Reorder clips through drag-and-drop and accessible move earlier/later controls.
- Scene/clip create, rename, duplicate and delete operations with confirmation for destructive changes.
- Filters for missing keyframes, pending review, rejected and stale assets.

### B. Clip keyframe editor
The selected clip must expose a dedicated two-panel viewer:

| Start Keyframe panel | End Keyframe panel |
|---|---|
| Actual image preview, not a text placeholder | Actual image preview, not a text placeholder |
| Role = START | Role = END |
| Frame index/timecode | Frame index/timecode |
| Asset name, media type, dimensions and aspect ratio | Asset name, media type, dimensions and aspect ratio |
| SHA-256/integrity status | SHA-256/integrity status |
| Attach/import/replace/remove action | Attach/import/replace/remove action |

Viewer requirements:
- Display both endpoint frames simultaneously on desktop; preserve a usable stacked layout on narrow screens.
- Provide fit-to-view, zoom, pan and image-open/inspect behavior without modifying the source asset.
- Clearly label the selected clip and its sequence position.
- Distinguish missing, loading, invalid, rejected, stale and approved image states.
- Never display an unverified placeholder as if it were a real keyframe.
- Selecting a different clip must update both frame panels and all clip metadata together.

### C. Clip direction and prompt panel
Each clip may contain:
- Short narrative purpose and action description.
- Start-frame visual prompt and end-frame visual prompt (stored separately).
- Motion/transition instruction explaining how the scene moves from start to end.
- Camera framing/movement.
- Duration and frame-rate/timebase metadata.
- Character, environment and prop references.
- Optional dialogue, voice/lip-sync and SFX references, linked by IDs rather than embedded as authoritative free text.

A prompt is not proof that a frame asset exists. Frame status is derived from the asset record and validation result.

## 3. Canonical data model

Use stable IDs and typed relationships. Do not store arbitrary image binaries in storyboard JSON.

- StoryboardProject: project ID, title, format profile, owner, revision and state.
- Sequence: sequence ID, project ID, title, ordered scene references, target aspect ratio, frame rate/timebase and optional total duration.
- Scene: scene ID, sequence ID, order index, title, narrative purpose and continuity/canon references.
- Clip: clip ID, scene ID, order index, duration, action description, camera instruction, transition instruction, prompt references and continuity references.
- Keyframe: keyframe ID, clip ID, role (START or END), asset ID, frame/time position, version, validation status and approval state.
- MediaAsset: asset ID, storage URI, MIME type, file size, width, height, aspect ratio, SHA-256, provenance and availability state.
- ContinuityLink: previous clip end keyframe, next clip start keyframe, linked character/environment/prop IDs and review findings.
- StoryboardRevision: immutable revision ID, parent revision, manifest hash, change summary, actor and timestamp.

Enforce uniqueness for (clip_id, role) within an active clip revision unless the product explicitly supports alternate takes. Alternate takes must have their own stable IDs and an explicit selected/approved state; they must not silently replace the active frame.

## 4. Keyframe and clip lifecycle

Suggested states:
- Clip: DRAFT, INCOMPLETE, READY_FOR_REVIEW, APPROVED, REJECTED, STALE.
- Keyframe: MISSING, ATTACHED, VALIDATING, VALID, INVALID, STALE, APPROVED, REJECTED.
- Sequence: DRAFT, IN_REVIEW, APPROVED, STALE.

Expected flow:
1. Create sequence, scene and clip.
2. Add/import a Start Keyframe asset.
3. Add/import an End Keyframe asset.
4. Validate image existence, readability, MIME, dimensions, aspect ratio and hash.
5. Review both frames with clip prompts, duration and motion direction.
6. Review continuity against adjacent clips and locked character/environment/prop references.
7. Approve the exact clip/keyframe revision.
8. Export the storyboard manifest and referenced assets.
9. If an approved frame or its canon dependency changes, mark affected clips/sequences stale and require review again.

## 5. Continuity controls

The editor must make adjacent clip continuity visible:
- Show the previous clip's End Keyframe beside the current clip's Start Keyframe.
- Show the current clip's End Keyframe beside the next clip's Start Keyframe.
- Surface mismatched character, costume, prop, environment, position, lighting, time-of-day or camera continuity references.
- Allow a reviewer to record a finding, accept a documented intentional change, or reject the pair.
- Record which exact keyframe asset versions were compared.

Automated visual similarity or AI observations are advisory findings only. They must not autonomously approve continuity or overwrite a locked asset.

## 6. Validation and acceptance rules

Deterministic checks:
- A clip cannot be READY_FOR_REVIEW without exactly one active Start and one active End keyframe.
- Referenced assets must exist and be readable.
- MIME type must be an allowed image type; dimensions and file size must be within configured limits.
- Aspect ratio must match the sequence profile or carry an explicit approved exception.
- Frame role, clip ID, asset ID, frame position and SHA-256 must match the persisted record.
- Clip order indices must be unique and stable within a scene.
- Scene order indices must be unique and stable within a sequence.
- Export manifest references must resolve to exact asset versions and hashes.
- Replacing an approved frame creates a new revision and marks impacted continuity reviews stale.

Human/semantic review:
- Start-to-end action must be understandable and consistent with the clip's stated duration.
- Adjacent clips must be reviewed for character, environment, prop and narrative continuity.
- Prompt-to-image match, visual quality and composition are reviewed with explicit findings.
- The system must distinguish NOT REVIEWED, PASS, FAIL and NOT VERIFIED; it must not infer PASS from asset presence.

## 7. MCP/API and artifact integration

Provide typed operations for:
- Create/read/update storyboard project, sequence, scene and clip.
- Reorder scenes/clips with deterministic ordering.
- Attach/replace/remove Start and End Keyframe asset references.
- Read keyframe metadata and preview URI.
- Submit/review/approve/reject exact keyframe or clip revisions.
- Retrieve continuity findings and stale-dependency impact.
- Export storyboard manifest, contact sheet/overview and referenced asset package.

The visual editor is the primary user interface. MCP/API tools are the automation boundary and must return IDs, state, validation findings and evidence—not base64 image data by default. Asset access must use authenticated, scoped URLs or the existing asset service.

## 8. Export contract

A storyboard export must preserve:
- sequence/scene/clip order;
- clip duration and timebase;
- Start and End Keyframe roles and exact asset IDs;
- asset URI/path, MIME, dimensions, aspect ratio, byte size and SHA-256;
- prompts, action, camera and transition metadata;
- character/environment/prop references;
- approval and continuity status;
- revision IDs and provenance.

Required outputs:
- machine-readable storyboard manifest (JSON);
- human-readable storyboard overview/contact sheet;
- asset package with deterministic paths and integrity manifest.

Video/animatic rendering is a later integration. Exporting a storyboard must not be described as rendering a finished video.

## 9. Implementation batches

### B18.1 — Data model and asset references
- [ ] Define storyboard/sequence/scene/clip/keyframe/continuity/revision schemas and migrations.
- [ ] Reuse W5 typed asset storage; add safe image metadata inspection and hash verification.
- [ ] Define sequence format profiles (aspect ratio, timebase/frame rate, dimension limits).
- [ ] Add fixtures and migration/backward-compatibility tests.

### B18.2 — Storyboard workspace and timeline
- [ ] Build sequence/scene/clip navigation and visual timeline/clip strip.
- [ ] Add create/rename/duplicate/delete and deterministic reorder actions.
- [ ] Add clip status indicators for missing, invalid, review, approved and stale keyframes.
- [ ] Add empty/loading/error states and accessible keyboard reorder controls.

### B18.3 — Start/End Keyframe editor
- [ ] Build the two-panel Start Keyframe / End Keyframe viewer.
- [ ] Show actual image previews side by side and responsive stacked presentation.
- [ ] Implement import/attach/replace/remove with explicit asset-role binding.
- [ ] Add fit, zoom, pan and metadata/integrity inspection.
- [ ] Persist clip-specific start/end prompts, motion, camera and duration metadata.

### B18.4 — Continuity review and approvals
- [ ] Compare previous End → current Start and current End → next Start.
- [ ] Add character/environment/prop lock references and review findings.
- [ ] Add exact-revision approve/reject and stale propagation.
- [ ] Ensure AI similarity checks remain advisory and cannot self-approve.

### B18.5 — Manifest and export
- [ ] Generate deterministic storyboard JSON and human-readable contact sheet.
- [ ] Export referenced keyframe assets with stable paths and SHA-256 manifest.
- [ ] Verify missing, altered, duplicate and unreferenced asset behavior.
- [ ] Add round-trip import/export tests.

### B18.6 — Integration and qualification
- [ ] Link clips to Phase 4 generation runs without treating a prompt as a produced image.
- [ ] Add MCP/API contract and UI end-to-end tests.
- [ ] Add large storyboard, reorder, replacement, stale-dependency and recovery tests.
- [ ] Publish candidate-commit evidence and a feature-specific GO/NO-GO decision.

## 10. Dependencies and non-goals

Dependencies:
- W5 Asset/Storage for typed image assets, file security, hashes and manifests.
- W7 Continuity and W8 Independent QC for cross-clip review and validation findings.
- W9 Revision/Repair for immutable edits and stale propagation.
- W10 Assembly/Release for reproducible export.
- W11 MCP/Integrations and W12 Security/Governance for authenticated asset operations.
- Phase 4 Generation Engine for optional future keyframe generation requests.

Non-goals for the initial editor release:
- generating images without a configured image provider;
- automatic video interpolation or rendering;
- facial/character identity guarantees based solely on similarity scores;
- automatic lip-sync or voice generation;
- approving a clip solely because both images exist.

## 11. Acceptance / exit gate

The workstream is not complete until:
1. A user can create a sequence, scenes and ordered clips from the editor.
2. Every clip visibly presents its Start and End Keyframe in the same editor view.
3. Both frames can be imported, replaced, inspected and persisted with stable asset IDs and SHA-256.
4. Reordering clips updates the saved sequence deterministically.
5. Missing/invalid assets and invalid dimensions/aspect ratios fail visibly and cannot receive PASS.
6. The previous-End/current-Start and current-End/next-Start continuity review is available and tied to exact asset revisions.
7. Approval is bound to an exact clip/keyframe revision; replacement makes prior approval stale.
8. Export contains ordered scenes/clips, both keyframes, prompt/clip metadata, approval findings and verifiable asset hashes.
9. UI/API, migration, security, accessibility and export tests pass on the candidate commit.
10. A storyboard with at least 20 clips can be opened, reordered, reviewed and exported without loss or mismatched frame pairing.

**Current status:** FORMALLY ADOPTED / PLANNED / NOT IMPLEMENTED. No visual editor, keyframe viewer or storyboard data model is claimed to exist until implementation and acceptance evidence are committed.
