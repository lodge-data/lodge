"""Canonical asset and host-method reference for the virtual App SDK."""

from typing import Any

HOST_METHODS: list[dict[str, Any]] = [
    {
        "name": "refreshData",
        "signature": "refreshData()",
        "note": (
            "Clears this preview's short-lived read cache before an explicit reload "
            "or poll timer; never call it on initial mount."
        ),
    },
    {"name": "listEntityTypes", "signature": "listEntityTypes()"},
    {
        "name": "countEntities",
        "signature": "countEntities({ entityType?, prop?, includeAll? })",
        "returns": "number",
    },
    {
        "name": "searchAddresses",
        "signature": "searchAddresses(query)",
        "returns": "[{ label, latitude, longitude }]",
        "note": "Find address candidates through managed geocoding in a signed-in project preview.",
    },
    {
        "name": "getOutbox",
        "signature": "getOutbox(before?)",
        "returns": "{ project_id, schedule, next_send_at, messages, next_before, senders }",
        "note": (
            "Read the email queue for the signed-in Main preview. Pass next_before to page "
            "older messages. project_id is the queue's project: link a person to connect Gmail "
            "for it at <Lodge origin>/connections/gmail/connect/<project_id>. "
            "Requires project operation execution authority. An app's public "
            "(hosted) link has no Outbox: getOutbox and updateOutbox reject there with code "
            "'outbox_unavailable_in_public_app' and no preview error, so detect it and say "
            "that sending works when the app is opened inside Lodge."
        ),
    },
    {
        "name": "updateOutbox",
        "signature": "updateOutbox(command)",
        "note": (
            "Queue a reviewed email with { command: 'queue', id, recipient, subject, body, "
            "send_after?, connector_id?, reply_to_message_id?, provider_thread_id?, in_reply_to?, "
            "follow_up? }; send_after is an ISO time with offset, at most a year ahead, before "
            "which it is not sent. Leave connector_id unset for cold sends to distribute evenly "
            "across enabled senders. Pass reply_to_message_id, provider_thread_id, or "
            "follow_up: true to pin the original sending mailbox and reply inside the same Gmail "
            "thread. Reuse the same UUID and fields to repeat a request safely. "
            "Move a queued message with { command: 'reschedule', id, send_after } (null sends at "
            "the next open slot). Cancel an unsent message "
            "with { command: 'cancel', id }. Send a test now with { command: 'send_test', "
            "subject, body, connector_id? }: it goes only to the signed-in person's own address "
            "with a [Test] subject, through the chosen, scheduled, or only Gmail connection, "
            "skips the queue and daily limit, allows 20 an hour, and the snapshot it returns "
            "adds test_sent_to. A project administrator can pause with "
            "{ command: 'pause' } or save { command: 'schedule', enabled, timezone_name, "
            "starts_at, ends_at, daily_limit, weekdays, connector_id?, senders? }. Each entry in "
            "senders accepts { connector_id, daily_limit, enabled?, warmup_enabled? }; enabling "
            "warmup ramps automatically from 5/day (+5 every 4 local days) up to daily_limit. "
            "Times are local HH:MM and weekdays is a bitmask with Monday as bit zero. Enabling "
            "requires Gmail connections permitted for scheduled sending. Returns the updated "
            "Outbox snapshot."
        ),
    },
    {
        "name": "promoteFile",
        "signature": "promoteFile(fileId, { folderId? })",
        "note": (
            "Register an uploaded video without reading its complete payload, or enqueue "
            "document processing. Returns { target_kind, status, assets, job_id }. Upload alone "
            "does not create a video or start a pipeline. Use folderId to place the registered "
            "asset beside a shared upload. asset.upload permits promotion of the caller's own "
            "files; existing content writers retain their broader authority."
        ),
    },
    {
        "name": "listPipelineTriggers",
        "signature": "listPipelineTriggers()",
        "note": (
            "List enabled webhook triggers explicitly approved with allow_app_runs=true. "
            "Requires Main, pipeline.run and current record access; returns definition_id, "
            "trigger_key, name and input_schema. Does not expose pipeline authoring "
            "configuration."
        ),
    },
    {
        "name": "startPipelineRun",
        "signature": "startPipelineRun(definitionId, triggerKey, payload, { eventId? })",
        "note": (
            "Start an approved trigger as the signed-in caller with pipeline.run. Validates "
            "declared inputs and input asset access. Reuse eventId to retry safely; the key is "
            "confined to this caller on Main. Returns { id, definition_id, status, error, "
            "cancel_requested, nodes }. Does not grant pipeline editing or enable unapproved "
            "triggers."
        ),
    },
    {
        "name": "getPipelineRun",
        "signature": "getPipelineRun(runId)",
        "note": (
            "Uncached status and step progress for a run initiated by the signed-in caller. "
            "Each node is { name, status, started_at, progress }; a running step that runs a "
            "model carries progress { phase, stage, percent, message, updated_at } read live "
            "from its model run, and progress is null otherwise. Requires pipeline.run and "
            "current definition access."
        ),
    },
    {
        "name": "listPipelineRuns",
        "signature": "listPipelineRuns({ active?, limit?: 1..50 })",
        "note": (
            "The signed-in caller's own app-trigger runs, newest first, with the same shape as "
            "getPipelineRun plus the inputs they submitted and created_at. active: true keeps "
            "only unfinished runs, so an app that reloads can find and keep polling its run. "
            "Requires pipeline.run and current definition access."
        ),
    },
    {
        "name": "cancelPipelineRun",
        "signature": "cancelPipelineRun(runId)",
        "note": (
            "Request cancellation of the caller's unfinished run; progress reports "
            "cancel_requested until worker cancellation completes."
        ),
    },
    {
        "name": "getEntityAvatar",
        "signature": "getEntityAvatar(entityId)",
        "returns": "Promise<blob URL string | null>",
        "note": "Fetches the authenticated stored avatar on demand. Revoke the returned URL with "
        "URL.revokeObjectURL when it is no longer rendered.",
    },
    {
        "name": "getAssetLineage",
        "signature": "getAssetLineage(kind, assetId, { direction?, depth?, maxNodes?, maxEdges?, "
        "maxMs? })",
    },
    {
        "name": "getAssetCitations",
        "signature": "getAssetCitations(kind, assetId, { direction?, emitterKind?, limit?, offset? "
        "})",
    },
    {"name": "getAssetUpstreamEvidence", "signature": "getAssetUpstreamEvidence(kind, assetId)"},
    {
        "name": "getFileUrl",
        "signature": "getFileUrl(fileId, contentType?)",
        "note": "Loads a project file through the authenticated Lodge bridge and returns a blob "
        "URL suitable for img or download links. Revoke the URL when the component "
        "unmounts. In hosted apps, signed-in members with asset.read.content read "
        "permitted project files, while anonymous visitors and guests read files cited "
        "as media evidence on readable records. It loads the whole file into memory, "
        "so never use it for video or audio: play those with VideoPane from @lodge/video.",
    },
    {
        "name": "listVideos",
        "signature": "listVideos({ limit?: 1..500, inFolder?: folderId, "
        "ownedInFolder?: folderId, after?: videoId })",
        "note": "The project's registered videos: { id, name, source_file_id, duration_seconds, "
        "width, height, ... }, most recently updated first. inFolder lists accessible videos in "
        "the folder. ownedInFolder returns videos and "
        "source files both created by the caller and placed in that folder on Main, newest "
        "first; continue after the last video's id.",
    },
    {"name": "getVideo", "signature": "getVideo(videoId)"},
    {
        "name": "getMediaUrl",
        "signature": "getMediaUrl(fileId)",
        "note": "{ url, contentType, expiresAt }: a short-lived URL a media element streams and "
        "seeks by byte range. Audio and video files only. VideoPane mints and refreshes "
        "these itself; call this only for a bare <audio> or <video> element. Hosted apps "
        "admit it like getFileContent. If it fails, show the failure; never fall back to "
        "getFileUrl or getFileContent, which load the whole file and are refused past 32 MiB.",
    },
    {
        "name": "getVideoStoryboard",
        "signature": "getVideoStoryboard(fileId)",
        "returns": "{ status: 'ready', tileWidth, tileHeight, columns, rows, times, sheetCount, "
        "overview } | { status: 'pending' } | { status: 'unavailable' }",
        "note": "Keyframe thumbnails of a video file for scrubbing. The first read starts the "
        "build. Poll a pending one no faster than every 15 seconds. Tile i sits on sheet "
        "floor(i / (columns * rows)); times[i] is its time in seconds. overview names up to "
        "columns * rows tiles spread over the whole video, drawn on the extra sheet sheetCount. "
        "VideoPane uses this itself for instant scrubbing.",
    },
    {
        "name": "getVideoStoryboardSheet",
        "signature": "getVideoStoryboardSheet(fileId, sheet)",
        "returns": "{ buffer: ArrayBuffer, contentType }",
        "note": "One storyboard sheet as JPEG bytes: a columns x rows grid of tiles. Sheet "
        "sheetCount is the overview sheet. Rejects for a sheet that does not exist.",
    },
    {
        "name": "previewTable",
        "signature": "previewTable(tableId, { limit?: 1..100, offset?, asOfTransaction? })",
        "note": "Continue while has_more is true, advancing offset by rows returned and "
        "pinning asOfTransaction to the first page's transaction_id.",
    },
    {
        "name": "getLiveSourceRow",
        "signature": "getLiveSourceRow(tableId, keyColumn, keyValue)",
        "note": "Reads the current row from a registered Google Sheets source. Requires access "
        "to all table rows and columns, the source connection's read grant, and an unchanged "
        "source schema; values are keyed by the spreadsheet's column headers.",
    },
    {
        "name": "uploadFile",
        "signature": (
            "uploadFile(file: Blob|File, { filename?, folderId?, signal?, "
            "resumeSessionId?, onSession?, onProgress? })"
        ),
        "note": "Resumable upload into the native workspace project using SHA-256-verified "
        "parts of at most 8 MiB. Returns the completed file receipt after worker-backed "
        "safety checks. Supports up to 50 GB when Azure Defender is configured; call "
        "getUploadLimits for the effective deployment limit. Upload parts, quarantine and "
        "completed files stay in Blob Storage with bounded memory and no host payload files. "
        "Save the session ID from onSession; resumeSessionId verifies every stored part "
        "against the selected file before continuing. onProgress receives the durable session "
        "including received_bytes, processed_bytes, phase and status. A folderId selects an "
        "authorized Library destination; otherwise My files placement applies. AbortSignal "
        "cancellation waits for server acknowledgement. An upload does not start a pipeline.",
    },
    {
        "name": "getUploadLimits",
        "signature": "getUploadLimits()",
        "returns": "{ max_file_bytes, chunk_bytes, direct_upload_bytes, session_ttl_seconds }",
        "note": "Effective deployment file-upload limits, including scanner admission.",
    },
    {
        "name": "getFileUpload",
        "signature": "getFileUpload(sessionId)",
        "returns": (
            "{ id, status, phase, received_bytes, processed_bytes, size_bytes, "
            "error_message, completed_file, ... }"
        ),
        "note": "Uncached progress for the signed-in user's upload in this project branch.",
    },
    {
        "name": "listFileUploads",
        "signature": "listFileUploads({ limit?: 1..50 })",
        "note": (
            "The signed-in user's unfinished uploads in this project branch, newest first, with "
            "getFileUpload's shape plus created_at. Pass a matching session id to uploadFile as "
            "resumeSessionId after the person selects the same file again."
        ),
    },
    {
        "name": "cancelFileUpload",
        "signature": "cancelFileUpload(sessionId)",
        "note": "Cancels an owned upload and fences its worker; completed files return a conflict.",
    },
    {
        "name": "searchAssets",
        "signature": "searchAssets(query?, { kinds?, size?: 1..200, offset?, includeArchived? })",
    },
    {
        "name": "fetchUrl",
        "signature": "fetchUrl(url, { method?, headers?, body? })",
        "note": "The preview frame's own fetch() is blocked; this goes through Lodge under the "
        "project's allowed-hosts setting. Resolves to { status, url, headers, body (text), "
        "truncated }. A rejection naming a host is an operator setting, not a bug. "
        "Authorization and Cookie headers are rejected.",
    },
    {
        "name": "uploadDocument",
        "signature": "uploadDocument(file: Blob|File, { filename? })",
        "returns": "{ document_id, status, job_id?, ... }",
        "note": "Ingests a document in the native workspace project. App-originated ingestion runs "
        "on a worker; queued results include job_id. The host pins project identity.",
    },
    {
        "name": "getDocumentPage",
        "signature": "getDocumentPage(documentId, page)",
        "note": "Reads the authorized document page and its element offsets.",
    },
    {
        "name": "verifyDocumentQuote",
        "signature": "verifyDocumentQuote(documentId, { quote, pageNumber?, chunkIndex?, chunkId? "
        "})",
        "note": "Supply exactly one of pageNumber, chunkIndex or chunkId; checks the quote against "
        "that source location.",
    },
    {
        "name": "assertPropertyFromDocument",
        "signature": "assertPropertyFromDocument(entityId, propertyName, { value, documentId, "
        "pageNumber, quote, chunkId?, corrects? })",
        "returns": "{ entity_id, property_name, citation, stored }",
        "note": "Writes the value only when the quote is on that page; otherwise rejects with 422 "
        "and writes nothing. Provenance and citations then show the page and quote.",
    },
    {
        "name": "getFileContent",
        "signature": "getFileContent(fileId)",
        "returns": "{ buffer: ArrayBuffer, contentType }",
        "note": "Reads complete authorized file bytes into memory; a response over 32 MiB is "
        "refused. In hosted apps, signed-in members with asset.read.content read permitted "
        "project files; anonymous visitors and guests read files cited as media evidence on "
        "readable records. Use VideoPane or getMediaUrl for audio and video.",
    },
    {
        "name": "getViewer",
        "signature": "getViewer()",
        "note": "Returns the viewer identity, permitted keys/tiles, and linkedRecords: every "
        "record linked to the viewer that they may read ({entityId, entityType, name}), for "
        "personalizing (my athletes are the athletes those records manage). Native preview is "
        "marked preview (signedIn stays false), fills user ({id, displayName, email}) with the "
        "previewing Lodge user so sign-offs and notes can name them (null under view-as), and "
        "fills linkedRecords for the previewing Lodge user, or the persona under view-as; app "
        "code never receives an authentication token. Operation runs record the real user "
        'regardless; prefer {"run": "executed_by_name"} bindings for who-did-it fields.',
    },
    {
        "name": "sources",
        "signature": "sources()",
        "returns": "Promise<string[]>",
        "note": "Asynchronous: await it before using the list (const ids = await sources()). "
        "The ids of the other projects this published app reads right now: sources "
        "declared at publishing that their own project's managers approved, while the "
        "publisher still reads them. In the native preview, the approved sources of the app's "
        "live publication that the previewing person can read too (none before the app is "
        "published). Use an id with ontologyOf or networkOf.",
    },
    {
        "name": "ontologyOf",
        "signature": "ontologyOf(sourceProjectId)",
        "returns": "the same reads as client.ontology(projectId) of the published package",
        "note": "Ontology reads of one source project from sources(). The host forwards the id "
        "and the server answers 404 for a project the app does not read, exactly as for one "
        "that does not exist. The native preview reads the same sources on their Main and "
        "refuses any other project. A source is read only; writes go to the app's own project.",
    },
    {
        "name": "networkOf",
        "signature": "networkOf(sourceProjectId)",
        "returns": "the same reads as client.network(projectId) of the published package",
        "note": "Network graph reads of one source project from sources(); same rules as "
        "ontologyOf.",
    },
    {
        "name": "holdsKey",
        "signature": "holdsKey(viewer, key)",
        "returns": "boolean",
        "note": "Tests a viewer key such as department:quality or department:*; does not grant "
        "access.",
    },
    {
        "name": "tileVisible",
        "signature": "tileVisible(viewer, tileId)",
        "returns": "boolean",
        "note": "Controls presentation of declared tiles; record authorization still applies.",
    },
    {
        "name": "setGuardianConsent",
        "signature": "setGuardianConsent(minorGuestId, consent)",
        "note": "Records or withdraws the signed-in guardian's consent in a published app. Normal "
        "relationship and authorization checks apply.",
    },
    {
        "name": "signOut",
        "signature": "signOut()",
        "note": "Ends a Lodge-issued verified-guest session in the host. External "
        "identity-provider apps sign out through their own provider; this method "
        "has no portable export.",
    },
    {
        "name": "getEntityBrief",
        "signature": "getEntityBrief(entityId, { scoreProperty?, signalDays? })",
    },
    {"name": "listEntityScores", "signature": "listEntityScores({ entityType?, limit? })"},
]
