# OneDrive connector

OneDrive imports files through Microsoft Graph. Choose **OneDrive** in connector
setup, choose account access, and click **Sign in with OneDrive**. Complete
Microsoft sign-in, browse available drives and folders by name, and select a
folder or explicitly choose **Everything in this drive**. Review before connecting.
Folder selection includes descendants. Users do not find or paste Graph item IDs.

The account is private by default. Share with selected projects, or organization-wide
when permitted, and enable unattended use only when project automations need it.
Folder creation requires reviewed Files.ReadWrite access. A drive ID also supports a SharePoint document library. Lodge enforces the selected folder scope separately
from Microsoft's consent. See [account access](account-access.md).

## Ingestion

The connector walks the selected folder and imports files through the standard
file pipeline. Document extraction, spreadsheet tables, and original-file
registration follow the selected ingestion settings. Preview shows which files
will be processed before a sync.

## Administration and troubleshooting

Lodge operators configure Microsoft sign-in once; customers do not create Entra
applications or client secrets. See [provider sign-in apps](oauth-apps.md).
Microsoft tenant policy may require administrator consent or MFA.

If access expires or is revoked, reconnect the account. Refresh tokens are rotated
and stored on the canonical account, so all authorized project bindings use the
same current credentials. Removing access in Lodge stops subsequent credential
use; previously imported data retains its project permissions and retention.

The drive list is limited to drives available through the connected user's
Microsoft Graph permissions. If a required drive is absent, confirm that the
user and the delegated application are authorized to access it.
