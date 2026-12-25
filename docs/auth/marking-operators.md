# Marking operators

A marking's current authorities determine who may give clearances, assign it to
records or fields, and remove their assignments. These are independent powers.
An authenticated person with an appointment can operate that marking without
receiving project-wide access-administration privileges or permission to read
its protected content. Delegated API credentials cannot approve these actions.

Vocabulary administration uses `marking.vocabulary.read` and
`marking.vocabulary.write`. Appointing operators uses
`marking.authority.manage`. These tenant capabilities neither clear someone to
read protected content nor substitute for an operator's current appointment.
Configuration project discovery returns project identities and names only.

Each manual assignment owns its own contribution. Adding operations to an
existing assignment adds restrictions; it cannot narrow the existing decision.
Removal withdraws only that assignment. Other rules, source-derived effects,
and sealed requirements continue to apply. Changing a marking's default
operations affects subsequent assignments; existing assignments keep their
recorded operations. Sealed mode is fixed when a marking is created.

A clearance is an ordinary managed grant rule for one marking and recipient.
Its application runs through the governance worker, with durable status,
progress, cancellation, and retry. Withdrawing it revokes that rule's existing
grants immediately. A separate rule may still give the recipient clearance.
Operators can inspect and control only jobs belonging to their marking and
current authority. Private worker inputs and unrelated rule metadata are not
returned by these controls.

Removing a manual assignment does not remove its sealed requirement. Two
independent, authenticated people with current removal authority must approve
the exact current source version. A person can withdraw their own consent even
after losing removal authority. Their own-approval list includes their saved
reason, approval time, and opaque references; it does not reveal current source
content or another person's approval. Changing the source invalidates the old
version's approvals.

When markings of several projects are combined into one tenant-wide marking (see
"Tenant access vocabulary" in `docs/auth/data-access.md`), holders of
any merged marking hold the unified one. If two labels with the same value merge
and either is sealed, the sealed label survives and its two-person removal rule
is unchanged. The combine needs removal authority over every sealed label
involved, so an operator with only grant or assign authority cannot start it.

Marking decisions and complete command audit evidence are private database
records. Application rollback retains the migrated schema and these records;
use a corrective forward migration instead of discarding field ownership or
approval history through a schema downgrade.


The admin Clearances workbench lists only the markings the person currently operates, with separate clearance and classification controls. Recipient searches return named people, groups, and roles for the selected marking. Clearance changes revoke the prior managed grant immediately and queue persisted application work; progress, cancellation, and retry remain scoped to that marking. Classification lists use “Restricted record” unless ordinary content admission supplies a name.

Access Control → Markings uses the original `marking.vocabulary.read`, `marking.vocabulary.write`, and `marking.authority.manage` capabilities. Those capabilities configure marking keys and appointments without granting clearance or authority to classify data. Names and future assignment operation defaults can change; the code and sealed creation mode remain fixed. An authority manager without vocabulary read can use an exact known marking reference.

Sealed removal requires two independent authenticated people to approve the same source version. Removing a manual assignment withdraws only that assignment source; sticky sealed requirements and independent rule requirements remain until their own authorized removal. “Your approvals” exposes only the person's own saved consent and permits withdrawal after their appointment is revoked.

The canonical HTTP surface is `/admin/access/projects/{project}/markings/{key}` with `assignments`, `clearances`, `principals`, `authorities`, `sealed-requirements`, and `jobs` subresources. Discovery and own consent use `/admin/access/markings/operated`, `/projects`, and `/my-approvals`. Every command binds an interactive person to the current transaction, tenant, project, key, exact action and arguments. API keys and service accounts cannot exercise personal marking authority. Legacy `/admin/markings`, `/admin/marking-assignments`, and `/admin/subject-scopes` administration endpoints are removed; subject policies are edited through canonical classification and grant rules.
