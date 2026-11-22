# Case-management system primer (Filevine-style)

Our firms use a case-management system shaped like Filevine. You don't need Filevine itself; this is the mental model the sample data follows.

## Projects
A **project** is one legal matter (one client, one incident). It has:
- `projectId`, `projectName` (usually "Client Name v. Defendant"), `phase` (Intake, Treating, Demand, Litigation...)
- `client`: a contact id
- `incidentDate`
- `team`: firm staff on the matter, each with a **role** (Attorney, Case Manager, Paralegal, Intake). Roles matter: firms often want the person in a given role notified, not whoever happened to create a task.
- `contacts`: other people and organizations linked to the matter, each with a relationship (Medical Provider, Insurance Carrier, Adjuster...).

## Contacts
A **contact** is a person or organization: `personId`, `fullName`, `personTypes`, `phones[]`, `emails[]`, `faxes[]`, `addresses[]`, `notes`. Contacts are shared across projects and maintained by firm staff, so they can be stale, incomplete or contradictory.

## Notes, tasks and comments
Activity lives in the project's **feed** as notes:
- A **note** has `noteId`, `projectId`, `author`, `createdAt`, `body`.
- A **task** is a note with `isTask: true`, an `assignee`, an optional `targetDate`, and `isCompleted`.
- Any note or task can have **comments** (a thread): `commentId`, `author`, `createdAt`, `body`.

## Mentions
People are notified by mentioning them in a note or comment:
- `@username` mentions someone directly; firms treat this as "you need to look at this".
- `+@username` is a lighter mention that firms often use for "FYI".

Which kind of mention a firm expects, and for whom, varies by firm.

## Documents
Files (signed authorizations, letters, received records) are attached to the project. In the sample data they appear as `documents[]` on a project with a `docId`, `filename` and `uploadedAt`.

## Our agent's identity
The agent is a user in each firm's system (username `casebot`). Tasks are assigned to it, people mention it, and it posts comments and notes as itself.
