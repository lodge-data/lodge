from pydantic import Field
from pydantic_settings import BaseSettings


class PublicAppSettings(BaseSettings):
    """Capacity and caching of apps published to anonymous visitors.

    Public-app requests run in their own admission lane, so a consumer launch
    cannot take the in-flight slots a tenant's own staff need, and one visitor
    or one address cannot take every slot of a publication.
    """

    #: Requests of one publication in flight at once, across every replica.
    public_app_max_concurrent_requests: int = Field(default=400, ge=1, le=100_000)
    #: Requests in flight for one anonymous visitor of a publication. The visitor
    #: is the id the public host sends in ``X-Lodge-Visitor``, or the address.
    public_app_max_concurrent_per_visitor: int = Field(default=16, ge=1, le=10_000)
    #: Requests in flight from one address to a publication. A school or carrier
    #: NAT puts many visitors behind one address, so this sits above the visitor cap.
    public_app_max_concurrent_per_address: int = Field(default=64, ge=1, le=100_000)
    #: Longest one database statement of a public read may run.
    public_app_statement_timeout_ms: int = Field(default=15_000, ge=100, le=55_000)
    #: Longest all database work of one public read may take together. Below the
    #: gateway's 60 s, so a refused read is answered rather than abandoned.
    public_app_request_budget_seconds: float = Field(default=30.0, ge=0.5, le=55.0)
    #: How long a browser or shared cache may reuse a public read before asking again.
    public_app_cache_max_age_seconds: int = Field(default=30, ge=0, le=86_400)
    #: How long a cache may keep serving a public read while it revalidates it.
    public_app_cache_stale_while_revalidate_seconds: int = Field(default=300, ge=0, le=86_400)

    #: How long an emailed guest sign-in link can be used, once.
    guest_sign_in_link_ttl_minutes: int = Field(default=15, ge=1, le=1_440)
    #: How long a guest's session lasts without use. Each use extends it, so a
    #: guest who opens the app regularly stays signed in.
    guest_session_idle_days: int = Field(default=30, ge=1, le=365)
    #: The longest a guest's session lasts from sign-in, however much it is used.
    guest_session_max_days: int = Field(default=90, ge=1, le=365)
    #: Sign-in links one guest may be sent per hour, whatever the app.
    guest_sign_in_links_per_hour: int = Field(default=5, ge=1, le=100)
    #: Password sign-in attempts from one address in each window, across apps.
    #: A school or carrier NAT puts many guests behind one address.
    guest_password_attempts_per_address: int = Field(default=30, ge=1, le=10_000)
    #: Password sign-in attempts for one email address in each window, from
    #: anywhere. Wrong answers in a row also lock the guest's password sign-in.
    guest_password_attempts_per_email: int = Field(default=10, ge=1, le=1_000)
    #: The window both limits above count in.
    guest_password_attempt_window_seconds: int = Field(default=900, ge=60, le=86_400)
    #: Wrong passwords or codes in a row that lock a guest's password sign-in.
    guest_password_failures_before_lockout: int = Field(default=5, ge=1, le=100)
    #: How long a locked password sign-in stays locked. A link still works.
    guest_password_lockout_minutes: int = Field(default=15, ge=1, le=1_440)
