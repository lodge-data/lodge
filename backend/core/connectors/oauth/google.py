"""Google connector sign-in registrations using the shared Google app."""

from dataclasses import replace
from types import MappingProxyType

from backend.core.connectors.oauth.spec import OAuthAppRegistration, OAuthProviderSpec

GOOGLE_OAUTH_APP = OAuthAppRegistration(
    namespace="oauth.google",
    app_name="Google",
    console_url="https://console.cloud.google.com/auth/overview",
    steps=(
        "In Google Cloud Console, select or create the project that will own Lodge's access.",
        "Under APIs & Services > Library, enable each API listed below.",
        "Open Google Auth platform. Under Data Access, add the scopes listed below.",
        "Under Audience, choose External for Lodge’s shared app, publish it so its status "
        "reads In production, and complete Google’s verification requirements. Internal is "
        "only for an organisation-owned app limited to its own Workspace users.",
        "Under Clients, create an OAuth client of type Web application and add every "
        "redirect URI listed below under Authorized redirect URIs, exactly as shown.",
        "Copy the client ID and client secret right away and save them in Lodge. Google "
        "shows the secret only when the client is created.",
    ),
)


#: Asked on every Google sign-in so the token response carries an ``id_token``
#: naming the Google account, which Lodge compares across reconnects.
GOOGLE_IDENTITY_SCOPES = ("openid", "email")
#: Google preselects ``login_hint`` in its account chooser; ``select_account``
#: shows the chooser even to a browser signed in to one account, and
#: ``consent`` keeps Google issuing a refresh token.
_GOOGLE_CHOOSE_ACCOUNT = "select_account consent"


GOOGLE_DRIVE_OAUTH = OAuthProviderSpec(
    key="google_drive",
    app=GOOGLE_OAUTH_APP,
    required_apis=("Google Drive API", "Google Sheets API"),
    display_name="Google Drive",
    authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
    token_url="https://oauth2.googleapis.com/token",
    # ``spreadsheets`` lets the connection write Google Sheets rows (the
    # ``google_drive`` Row writer). Connections made before it was added keep
    # syncing; a Sheets write through them asks the operator to reconnect.
    scopes=(
        "https://www.googleapis.com/auth/drive.readonly",
        "https://www.googleapis.com/auth/spreadsheets",
        *GOOGLE_IDENTITY_SCOPES,
    ),
    client_id_setting="google_drive_client_id",
    client_secret_setting="google_drive_client_secret",
    fallback_client_id_setting="oidc_client_id",
    fallback_client_secret_setting="oidc_client_secret",
    fallback_oidc_provider_url="https://accounts.google.com",
    login_hint_param="login_hint",
    choose_account_prompt=_GOOGLE_CHOOSE_ACCOUNT,
    extra_authorize_params=MappingProxyType(
        {
            "access_type": "offline",
            "prompt": "consent",
        }
    ),
    client_credentials_help=(
        "Set LODGE_GOOGLE_DRIVE_CLIENT_ID and LODGE_GOOGLE_DRIVE_CLIENT_SECRET, "
        "or configure Google Workspace OIDC with LODGE_OIDC_PROVIDER_URL="
        "https://accounts.google.com and a client that allows the Drive "
        "connector callback URL."
    ),
)


#: The account action that lets a Gmail login send mail as its mailbox.
GMAIL_SEND_ACTION = "gmail.send"

GMAIL_OAUTH = OAuthProviderSpec(
    key="gmail",
    app=GOOGLE_OAUTH_APP,
    required_apis=("Gmail API",),
    display_name="Gmail",
    authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
    token_url="https://oauth2.googleapis.com/token",
    # ``gmail.send`` alongside ``gmail.readonly``: the same connected
    # account both syncs mail in AND serves as an outbound send
    # identity for automations/operations (the ``gmail`` email
    # provider). Accounts connected before the send scope was added
    # keep working for sync; sending through them fails with Google's
    # insufficient-scope error until the operator reconnects.
    scopes=(
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/gmail.send",
        *GOOGLE_IDENTITY_SCOPES,
    ),
    # Same Google-Cloud OAuth client app as Drive (one app can grant
    # tokens for multiple Google APIs). Operators who already
    # configured google_drive_client_id/secret for the Drive
    # connector get Gmail for free; the *scopes* declared above are
    # what make the resulting token Gmail-scoped rather than
    # Drive-scoped.
    client_id_setting="google_drive_client_id",
    client_secret_setting="google_drive_client_secret",
    fallback_client_id_setting="oidc_client_id",
    fallback_client_secret_setting="oidc_client_secret",
    fallback_oidc_provider_url="https://accounts.google.com",
    login_hint_param="login_hint",
    choose_account_prompt=_GOOGLE_CHOOSE_ACCOUNT,
    # ``access_type=offline`` + ``prompt=consent`` together force
    # Google to issue a refresh_token on every consent — without
    # both, returning users get only an access_token and the next
    # sync after the 1-hour expiry breaks. Same recipe as
    # GOOGLE_DRIVE_OAUTH; Gmail behaves identically.
    extra_authorize_params=MappingProxyType(
        {
            "access_type": "offline",
            "prompt": "consent",
        }
    ),
    client_credentials_help=(
        "Set LODGE_GOOGLE_DRIVE_CLIENT_ID and LODGE_GOOGLE_DRIVE_CLIENT_SECRET "
        "to the shared Google Drive OAuth client used by the Drive connector, "
        "or configure Google Workspace OIDC with LODGE_OIDC_PROVIDER_URL="
        "https://accounts.google.com and a client that allows the Gmail "
        "connector callback URL. No Gmail-specific variables are required."
    ),
)


GOOGLE_CALENDAR_OAUTH = OAuthProviderSpec(
    key="google_calendar",
    app=GOOGLE_OAUTH_APP,
    required_apis=("Google Calendar API",),
    display_name="Google Calendar",
    authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
    token_url="https://oauth2.googleapis.com/token",
    # Events on every calendar the user can reach (read and write), plus the
    # calendar list so the owner can choose which calendars a connection reads.
    scopes=(
        "https://www.googleapis.com/auth/calendar.events",
        "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
        *GOOGLE_IDENTITY_SCOPES,
    ),
    # The same Google Cloud client as Drive and Gmail; the scopes above make
    # the token Calendar-scoped.
    client_id_setting="google_drive_client_id",
    client_secret_setting="google_drive_client_secret",
    fallback_client_id_setting="oidc_client_id",
    fallback_client_secret_setting="oidc_client_secret",
    fallback_oidc_provider_url="https://accounts.google.com",
    login_hint_param="login_hint",
    choose_account_prompt=_GOOGLE_CHOOSE_ACCOUNT,
    extra_authorize_params=MappingProxyType({"access_type": "offline", "prompt": "consent"}),
    client_credentials_help=(
        "Set LODGE_GOOGLE_DRIVE_CLIENT_ID and LODGE_GOOGLE_DRIVE_CLIENT_SECRET "
        "to the shared Google OAuth client used by the Drive and Gmail connectors, "
        "and enable the Google Calendar API on its Google Cloud project. No "
        "Calendar-specific variables are required."
    ),
)


#: Lets Lodge change staff accounts (name, organizational unit, suspended).
DIRECTORY_USER_SCOPE = "https://www.googleapis.com/auth/admin.directory.user"
#: Lets Lodge add a mailbox alias to a staff account.
DIRECTORY_ALIAS_SCOPE = "https://www.googleapis.com/auth/admin.directory.user.alias"

GOOGLE_DIRECTORY_OAUTH = replace(
    GOOGLE_DRIVE_OAUTH,
    key="google_directory",
    display_name="Google Workspace directory",
    scopes=(
        "https://www.googleapis.com/auth/admin.directory.user.readonly",
        DIRECTORY_ALIAS_SCOPE,
        DIRECTORY_USER_SCOPE,
        *GOOGLE_IDENTITY_SCOPES,
    ),
    required_apis=("Admin SDK API",),
    client_credentials_help=(
        "Configure Lodge's Google OAuth app, enable Admin SDK API, and register the "
        "Google Workspace directory callback URL shown in Integrations."
    ),
)
