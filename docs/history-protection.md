# Milestone 32 — protect referenced skill history

## Problem and fix

Previously, deleting a requested SkillListing made Django's deletion collector
cascade through BarterRequest, BarterMessage and BarterSession. CreditTransaction
and Review survived with their session reference set to NULL. Offered/delivered
skill relationships could also be detached by deleting the referenced listing.

Three ForeignKeys now use PROTECT:
- BarterRequest.requested_skill
- BarterRequest.offered_skill
- BarterSession.delivered_skill

Protection covers all request statuses, instance/queryset ORM deletion and the
owner-facing delete endpoint. The POST endpoint locks the listing row, as barter
creation does, and catches ProtectedError to return an understandable HTTP 409.
The GET confirmation page explains the restriction and omits the delete button
when references exist. A new reference between GET and POST is still protected.
Unused skills retain the original confirmation and CSRF-protected deletion flow.

No archive subsystem was added. is_hidden remains moderator-owned and is not
changed when deletion is blocked. Existing availability choices can still be
edited; they are labels, not a new server-side ban on requesting a listing.
Admin deletion/bulk deletion was already disabled and remains disabled.

## Migration impact and approval boundary

New migration: barters.0005_protect_skill_history, depending on barters.0004 and
skills.0002. It contains exactly three AlterField operations. No fields/tables
are added, dropped or renamed; nullability, IDs and existing values are unchanged.
There is no data migration and no repair/reconstruction of previously lost data.

Django PROTECT is an ORM deletion policy, not a new PostgreSQL ON DELETE action.
The existing PostgreSQL foreign keys independently reject a referenced row's
raw deletion; isolated tests verify this with deferred constraints checked before
rollback. `sqlmigrate barters 0005` shows three no-op AlterField SQL sections.
The approved development migration was applied on 2026-10-28. It records the
policy in Django migration state and normal migration bookkeeping; it does not
rewrite business records.

Before applying only barters.0005, a private custom-format PostgreSQL backup
was verified by checksum, archive listing and an isolated restore. All 26 tables
matched by counts and data fingerprints. Logical schemas matched; dropped-column
positions and equivalent CHECK-constraint cast representations were harmless
restore differences. After migration, all 25 non-migration tables matched the
backup; only expected migration bookkeeping advanced. No migrations remained
pending. The complete suite runs against a separate PostgreSQL test database,
which Django destroys normally. No real business records were modified.

Reference: https://docs.djangoproject.com/en/5.2/ref/models/fields/#django.db.models.ForeignKey.on_delete

## Regression updates

The old offered-skill SET_NULL test now expects ProtectedError and preservation
of the original FK. Two existing historical-rendering tests simulate an already
missing delivered_skill reference in isolated fixtures rather than deleting a
newly protected skill. They retain their original completion/history assertions;
legacy null references remain supported and are not backfilled or fabricated.

The new test module covers all request statuses, requested/offered/delivered
references, ORM bulk-delete atomicity, settled chat/review/notification/ledger
preservation, unchanged wallet balances, owner/outsider/guest permissions, CSRF,
admin deletion restrictions, reference creation between GET and POST, raw SQL FK
enforcement and deletion of unused skills. Financial/settlement services are
unchanged. Test emails use locmem; no live mail is sent.

## Manual review without touching existing records

1. As the owner, open /skills/my/ and follow Delete for an existing referenced
   listing. GET /skills/<skill-id>/delete/ should explain that the skill is part
   of an exchange, show Edit skill availability/Back to My Skills and no Delete
   skill permanently button. Existing history and balances remain intact.
2. Inspect this page in both themes and at desktop/mobile widths. Existing
   shared styles are reused; there is no redesign or new static dependency.
3. The edit/back links must retain the current owner permissions. A different
   member must receive 404 for the protected owner's delete route; a guest
   must be redirected to login.
4. Use a separately configured disposable QA database for POST/deletion cases:
   a forged referenced-skill POST returns 409 without changing records; an unused
   listing retains the original confirmation and successful deletion behavior.
5. In that disposable environment, confirm requested/offered skills cannot be
   removed after a two-party settlement; session, messages, review, two signed
   ledger entries and both wallet balances remain unchanged. Do not recreate
   these cases by changing dates or deleting real development records.

## Deliberate limits

This change prevents loss initiated by skill deletion through normal user/admin
workflows and ORM deletion of referenced skills. It does not implement universal
history retention against privileged direct database changes, direct deletion of
barters/accounts, or deliberate clearing of references. Existing administrative
restrictions remain in force; no public barter/account deletion feature is added.
No old detached/lost history can be recovered by this migration. Concurrent
normal barter creation and deletion share the listing lock; arbitrary privileged
writes outside those workflows remain outside this milestone.

Release branch: feature/milestone-32-history-protection. Finalization is
owner-authorized; the pull request must remain open and unmerged for owner review.


## Executed verification

- Focused history/model/workflow tests: 47 passed, 0 failed, 0 skipped.
- Complete isolated PostgreSQL suite: 686 passed, 0 failed, 0 skipped.
- Django system check: no issues. Migration drift: none.
- Development barters.0005_protect_skill_history is applied; migrate --check
  reports no pending migrations. All three skill ForeignKeys use PROTECT.
- git diff --check passes. Only the nine reviewed Milestone 32 files are in scope.
- Existing environment: Python 3.11.9 / Django 5.2.18. Python 3.12 was not
  independently executed; the working environment was not replaced.
- Owner-approved browser check: GET /skills/7/delete/ for the referenced
  German-language listing explains the restriction, has no permanent-delete
  button, and retains Edit skill availability and Back to My Skills actions.
  No destructive browser action or real record edit was needed.
- Referenced POST, unreferenced deletion, admin restrictions, non-owner denial,
  CSRF and ledger preservation are covered by isolated automated tests. Broader
  manual theme/viewport and disposable deletion checks remain optional follow-up.
  No live email was sent.
