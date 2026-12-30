"""Lodge-managed sign-in for catalog providers with scoped OAuth grants."""

from types import MappingProxyType

from backend.core.connectors.oauth.spec import OAuthAppRegistration, OAuthProviderSpec

AIRTABLE_OAUTH = OAuthProviderSpec(
    key="airtable",
    display_name="Airtable",
    authorize_url="https://airtable.com/oauth2/v1/authorize",
    token_url="https://airtable.com/oauth2/v1/token",
    scopes=("schema.bases:read", "data.records:write"),
    client_id_setting="airtable_client_id",
    client_secret_setting="airtable_client_secret",
    token_response_credential_key="access_token",
    stored_credential_key="api_key",
    token_auth_basic=True,
    persist_rotating_tokens=True,
    app=OAuthAppRegistration(
        namespace="oauth.airtable",
        app_name="Airtable",
        console_url="https://airtable.com/create/oauth",
        steps=(
            "Enable schema.bases:read and data.records:write.",
            "Register the callback URL shown below and save the client ID and secret.",
            "Users choose the bases or workspaces available to Lodge when they sign in.",
        ),
    ),
)

GITHUB_OAUTH = OAuthProviderSpec(
    key="github",
    display_name="GitHub",
    authorize_url="https://github.com/login/oauth/authorize",
    token_url="https://github.com/login/oauth/access_token",
    scopes=(),
    client_id_setting="github_client_id",
    client_secret_setting="github_client_secret",
    token_response_credential_key="access_token",
    stored_credential_key="personal_access_token",
    persist_rotating_tokens=True,
    app=OAuthAppRegistration(
        namespace="oauth.github",
        app_name="GitHub App",
        console_url="https://github.com/settings/apps",
        steps=(
            "Enable Pull requests and Metadata read access and Issues write for issue creation.",
            "Enable expiring user access tokens; leave authorization during installation disabled.",
            "Register the callback URL below and save the app's client ID and client secret.",
            "Save the app slug from github.com/apps/<slug>. Users install the app "
            "on selected repositories and authorize their own account.",
        ),
    ),
)

HUBSPOT_OAUTH = OAuthProviderSpec(
    key="hubspot",
    display_name="HubSpot",
    authorize_url="https://app.hubspot.com/oauth/authorize",
    # OAuth v3 takes every parameter in the form body; HubSpot retires the v1
    # token endpoint on Feb 16 2027.
    token_url="https://api.hubspot.com/oauth/v3/token",
    scopes=(
        "oauth",
        "crm.objects.contacts.read",
        "crm.objects.contacts.write",
        "crm.objects.companies.read",
        "crm.objects.companies.write",
        "crm.objects.deals.read",
        "crm.objects.deals.write",
        "crm.objects.owners.read",
    ),
    client_id_setting="hubspot_client_id",
    client_secret_setting="hubspot_client_secret",
    supports_pkce=False,
    # Access tokens last 30 minutes; the refresh token is stored beside them
    # and every refresh persists whatever HubSpot returns.
    token_response_credential_key="access_token",
    stored_credential_key="access_token",
    persist_rotating_tokens=True,
    app=OAuthAppRegistration(
        namespace="oauth.hubspot",
        app_name="HubSpot",
        console_url="https://app.hubspot.com/developer",
        steps=(
            "Install the HubSpot CLI and run hs project create. Choose App, set distribution "
            "to private, and set auth to oauth.",
            "In the project's app-hsmeta.json, add every redirect URL listed below to "
            "config.auth.redirectUrls and every scope listed below to "
            "config.auth.requiredScopes, exactly as shown.",
            "Run hs project upload to build and deploy the app.",
            "In HubSpot, open Development > Projects, select the app, and open its Auth tab. "
            "Copy the client ID and client secret, then save them in Lodge.",
            "On the Distribution tab, choose Add approved account(s) and add each HubSpot "
            "account that will connect to Lodge.",
        ),
    ),
)


SALESLOFT_OAUTH = OAuthProviderSpec(
    key="salesloft",
    display_name="Salesloft",
    authorize_url="https://accounts.salesloft.com/oauth/authorize",
    token_url="https://accounts.salesloft.com/oauth/token",
    # Salesloft grants the access configured on the app itself; the authorize
    # request carries no scope parameter.
    scopes=(),
    client_id_setting="salesloft_client_id",
    client_secret_setting="salesloft_client_secret",
    supports_pkce=False,
    token_response_credential_key="access_token",
    stored_credential_key="access_token",
    persist_rotating_tokens=True,
    app=OAuthAppRegistration(
        namespace="oauth.salesloft",
        app_name="Salesloft",
        console_url="https://accounts.salesloft.com/oauth/applications",
        steps=(
            "Sign in to the customer's own Salesloft team as a team admin. Unless Lodge is on "
            "Salesloft's partner allowlist, the application must be created in the team that "
            "will connect.",
            "Open Your Applications > OAuth Applications and choose Create New.",
            'Set Application Type to "No - private team application" and Grant Type to '
            "Authorization Code.",
            "Add every redirect URI listed below, exactly as shown.",
            "Select the scopes people:read, people:write, accounts:read, cadences:read, "
            "cadences:write, activities:read, emails:read, and calls:read.",
            "Copy the application ID and secret, then save them in Lodge as the client ID "
            "and client secret.",
        ),
    ),
)


DOCUSIGN_OAUTH = OAuthProviderSpec(
    key="docusign",
    display_name="DocuSign",
    # DocuSign signs developer accounts in at account-d.docusign.com and live
    # accounts at account.docusign.com; LODGE_DOCUSIGN_OAUTH_HOST selects one.
    authorize_url="https://{tenant}/oauth/auth",
    token_url="https://{tenant}/oauth/token",
    # ``extended`` keeps the refresh token alive while it is used.
    scopes=("signature", "extended"),
    client_id_setting="docusign_client_id",
    client_secret_setting="docusign_client_secret",
    tenant_setting="docusign_oauth_host",
    tenant_default="account.docusign.com",
    token_auth_basic=True,
    app=OAuthAppRegistration(
        namespace="oauth.docusign",
        app_name="DocuSign",
        console_url="https://admindemo.docusign.com/apps-and-keys",
        steps=(
            "Each customer creates its own private integration key in its own DocuSign "
            "account. One key shared across customers is a Public integration, which "
            "requires the DocuSign Partner Program.",
            "Build and test in a DocuSign developer account. Open "
            "admindemo.docusign.com/apps-and-keys and choose Add App and Integration Key.",
            "Under Authentication, set User Application to Yes so the app stores a secret "
            "and uses Authorization Code Grant.",
            "Choose ADD SECRET KEY and copy the key before you save. DocuSign shows it only once.",
            "Under Additional settings > Redirect URIs, choose ADD URI for every redirect URI "
            "listed below, exactly as shown.",
            "Copy the Integration Key (the client ID) and the secret key, then save them in Lodge.",
            "To connect live accounts, open Actions > Select Go-Live account and complete "
            "DocuSign's review. In the production account, add a new secret key and add the "
            "redirect URIs again, then save that key's secret in Lodge.",
        ),
    ),
)


#: Asked for only when sending messages is allowed: posting, messaging a person, matching
#: the person who clicks by their email, and the /lodge command.
SLACK_SEND_SCOPES = (
    "chat:write",
    "im:write",
    "mpim:write",
    "users:read",
    "users:read.email",
    "commands",
)

SLACK_OAUTH = OAuthProviderSpec(
    key="slack",
    display_name="Slack",
    authorize_url="https://slack.com/oauth/v2/authorize",
    token_url="https://slack.com/api/oauth.v2.access",
    # Bot scopes. Reading and listing channels always; the rest only when
    # posting or editing messages is allowed (see provider_for_access).
    scopes=(
        "channels:read",
        "channels:history",
        "groups:read",
        "groups:history",
        *SLACK_SEND_SCOPES,
    ),
    client_id_setting="slack_client_id",
    client_secret_setting="slack_client_secret",
    supports_pkce=False,
    # Bot tokens do not expire unless the app turns on token rotation.
    token_response_credential_key="access_token",
    stored_credential_key="access_token",
    app=OAuthAppRegistration(
        namespace="oauth.slack",
        app_name="Slack",
        console_url="https://api.slack.com/apps",
        steps=(
            "Open api.slack.com/apps, choose Create New App, then From scratch. Name it Lodge "
            "and pick any workspace to develop in.",
            "Under OAuth & Permissions, add every redirect URL listed below, exactly as shown.",
            "Under Bot Token Scopes, add channels:read, channels:history, groups:read, "
            "groups:history, chat:write, im:write, mpim:write, users:read, and users:read.email.",
            "Leave token rotation off.",
            "Under Manage Distribution, turn on public distribution so other workspaces can "
            "install the app.",
            "To let people answer from Slack, turn on Interactivity & Shortcuts. Set both the "
            "Request URL and the Options Load URL to your Lodge address followed by "
            "/api/connectors/slack/interactions.",
            "Under Slash Commands, create /lodge with that same address as its Request URL.",
            "Under Basic Information, copy the client ID, client secret, and signing secret, "
            "then save them in Lodge.",
        ),
    ),
)


ASANA_OAUTH = OAuthProviderSpec(
    key="asana",
    display_name="Asana",
    authorize_url="https://app.asana.com/-/oauth_authorize",
    token_url="https://app.asana.com/-/oauth_token",
    # Write scopes are requested only when task changes are allowed.
    scopes=(
        "workspaces:read",
        "projects:read",
        "tasks:read",
        "users:read",
        # Who is on which team, and their role there, for the users table.
        "teams:read",
        "team_memberships:read",
        "tasks:write",
        "stories:write",
    ),
    client_id_setting="asana_client_id",
    client_secret_setting="asana_client_secret",
    # Access tokens last an hour; the refresh token beside them renews them.
    token_response_credential_key="access_token",
    stored_credential_key="access_token",
    persist_rotating_tokens=True,
    app=OAuthAppRegistration(
        namespace="oauth.asana",
        app_name="Asana",
        console_url="https://app.asana.com/0/my-apps",
        steps=(
            "Open app.asana.com/0/my-apps and choose Create new app. Name it Lodge.",
            "Under OAuth, add every redirect URL listed below, exactly as shown.",
            "Under Permission scopes, choose specific scopes: workspaces:read, projects:read, "
            "tasks:read, users:read, teams:read, team_memberships:read, tasks:write, and "
            "stories:write.",
            "Under Manage distribution, choose Any workspace, or only the workspaces that "
            "will connect.",
            "Copy the client ID and client secret, then save them in Lodge.",
        ),
    ),
)


JIRA_OAUTH = OAuthProviderSpec(
    key="jira",
    display_name="Jira",
    authorize_url="https://auth.atlassian.com/authorize",
    token_url="https://auth.atlassian.com/oauth/token",
    scopes=("read:jira-work", "read:jira-user", "write:jira-work", "offline_access"),
    client_id_setting="jira_client_id",
    client_secret_setting="jira_client_secret",
    extra_authorize_params=MappingProxyType({"audience": "api.atlassian.com", "prompt": "consent"}),
    supports_pkce=False,
    # Access tokens last an hour and every refresh issues a new refresh token.
    token_response_credential_key="access_token",
    stored_credential_key="access_token",
    persist_rotating_tokens=True,
    app=OAuthAppRegistration(
        namespace="oauth.jira",
        app_name="Atlassian",
        console_url="https://developer.atlassian.com/console/myapps",
        steps=(
            "Open developer.atlassian.com/console/myapps and choose Create, then OAuth 2.0 "
            "integration. Name it Lodge.",
            "Enable the Jira API scopes read:jira-work, read:jira-user and write:jira-work.",
            "Under Authorization, add every callback URL listed below, exactly as shown.",
            "Under Distribution, make the app sharable so other Atlassian sites can connect.",
            "Under Settings, copy the client ID and secret, then save them in Lodge.",
        ),
    ),
)


DROPBOX_SIGN_OAUTH = OAuthProviderSpec(
    key="dropbox_sign",
    display_name="Dropbox Sign",
    authorize_url="https://app.hellosign.com/oauth/authorize",
    token_url="https://app.hellosign.com/oauth/token",
    # Dropbox Sign grants the scopes chosen on the app itself.
    scopes=(),
    client_id_setting="dropbox_sign_client_id",
    client_secret_setting="dropbox_sign_client_secret",
    supports_pkce=False,
    token_request_includes_state=True,
    refresh_url="https://app.hellosign.com/oauth/token?refresh",
    token_response_credential_key="access_token",
    stored_credential_key="access_token",
    persist_rotating_tokens=True,
    app=OAuthAppRegistration(
        namespace="oauth.dropbox_sign",
        app_name="Dropbox Sign",
        console_url="https://app.hellosign.com/home/myAccount#api",
        steps=(
            "In Dropbox Sign, open Settings, then API, and choose Create app under API apps.",
            "Set the OAuth callback URL to the first redirect URL listed below, exactly as shown.",
            "Under OAuth scopes, choose Basic account info, Signature requests, and Templates.",
            "Copy the client ID and OAuth secret, then save them in Lodge.",
            "Dropbox Sign must approve the app before other accounts can sign in. Submit it "
            "for approval from the same page. You can test with your own account first.",
        ),
    ),
)
