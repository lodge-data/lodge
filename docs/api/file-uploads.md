import VideoEmbed from '@site/src/components/VideoEmbed';

# Large file uploads

Native App Workspace apps, the Library, and external TypeScript clients share
the same resumable file uploader. It sends SHA-256-verified parts of at most
8 MiB. Upload parts, quarantine objects and completed files are held in object
storage. The large-file path uses bounded memory and never writes payloads to
host temporary files. Application encryption streams directly into Blob Storage.

`uploadFile(file, { filename?, folderId?, signal?, resumeSessionId?, onSession?,
onProgress? })` returns the completed file receipt after its safety check.
Save the session ID from `onSession` to resume after reopening a page. Resuming
verifies every stored part against the selected file; filename and size alone
are insufficient. Verification reads the stored prefix from Blob Storage and
hashes the corresponding local slices. It does not resend that prefix.
`getFileUpload(id)` reports transfer and finalization progress;
`cancelFileUpload(id)` cancels and fences the worker. A failed network request
preserves staging so the upload can resume. Explicit cancellation releases it.
The Library keeps a failed transfer's session while its upload dialog is open;
retrying that row verifies and reuses the confirmed parts.

Without `folderId`, personal uploads follow normal My files placement. A named
folder is checked under the uploader's permissions. The worker rechecks the
user, credential, project policies and destination before committing. Folder
access does not grant permission to edit models, pipelines or project settings.
Uploading a file does not start a pipeline. For video intake, call
`promoteFile(file.id)` to register the video, then pass the returned video ID
and other declared inputs to `startPipelineRun`. The project's administrator
must explicitly enable `allow_app_runs` on that webhook trigger, and the caller
needs `pipeline.run` plus current access to the referenced records. This grants
execution of approved inputs without pipeline editing or training authority.
Use `getPipelineRun` for progress and `cancelPipelineRun` for cancellation.

## Upload files in Lodge

<VideoEmbed src="tAP6RGQfA0c" title="How to upload files" caption="A short how-to video. The steps are written out here too." />

1. In the Library, select **New**, then **Upload files**.
2. Select **Choose or drop files**, pick your files, and select **Continue**.
3. Review where each file goes, then select the **Upload** button. Lodge keeps the original file and turns
   each worksheet of a spreadsheet into a table.

## Whole-file scanning

Files within ClamAV's 2047 MiB ceiling use the existing scanner. Larger files
require Azure Defender for Storage and are limited to 50,000,000,000 bytes.
The API reports the deployment's effective limit before accepting a session.
Missing configuration, a non-clean verdict, scanner errors and timeouts refuse
release of the file.

The worker assembles the complete plaintext object in a separate private Azure
Blob quarantine container. Azure provides encryption at rest; application
encryption is applied after the scan because Defender cannot inspect
client-encrypted ciphertext. The worker verifies the scanned object's ETag,
size and full SHA-256 while streaming it into the ordinary encrypted object
container. It does not scan isolated parts as a substitute for a whole-file scan.
Scan waiting yields the worker; durable leases, recovery, progress and cancel
continue through the upload session.

Scanning and Blob writes do not hold a database transaction open. Before the
file is published, the worker starts a fresh transaction and rechecks the
uploader, project policies, destination and upload lease.
The captured folder or My files destination remains active through the commit,
when the database creates the file's Library placement.
If the connection fails during the final commit, the worker checks the saved
upload receipt before removing the Blob; a committed file keeps its bytes.

Deployments preserve a worker that is checking or saving a file. If the worker
crashes, recovery retries retained Blob staging without resending the upload.
Completed quarantine objects are reused. Repeating an unfinished stage restarts
its displayed progress while the work clock continues to detect real progress.

A role with `asset.upload` can create new files and promote its own uploads,
without `asset.write.content` or permission to edit existing shared assets.
Use the same authorized `folderId` for `uploadFile` and `promoteFile` when a
video and its source file need a shared destination.

An authenticated uploader can find those videos later with
`listVideos({ ownedInFolder: folderId, limit: 500, after })`. This returns only
videos and source files created by that person and currently in that folder on
Main. Pass the last video's ID as `after` until a page has fewer than the
requested limit. The cursor is checked against the same access and ownership
rules. Saving a video does not require selecting a pipeline or starting a run.

App processing triggers run on Main because their shared ingress ledger is
operational state on Main. For an upload-and-process flow, call
`listPipelineTriggers` before uploading so an unsupported branch is rejected
before a large transfer. File uploads retain
their normal branch scope; run status remains confined to its branch and caller.
