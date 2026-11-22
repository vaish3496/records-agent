Take-Home: Records Request Agent
Context
We build an AI case assistant that law firms use as a teammate inside their case-management system. Staff assign tasks such as "request records and bills from these providers." It finds where to send, drafts the request, gets whatever approval is needed, sends, follows up (calls the provider) and reports back to the firm.
Every firm works differently, and their expectations change over time.
The task
Design and build a first version of a records request agent that can serve the three firms below. The firms are fictional, but the requirements are realistic.
Firm A: Harlow & Pike
Paralegals assign tasks. Nothing goes out unless the assigning paralegal approves the exact draft.
They only want to hear from the agent when they need to act.
Firm B: Delgado Law
No approvals needed; the agent may send on its own.
Outcomes are logged as case notes, not on the task.
One insurer, Granite Mutual, must never be emailed.
The agent must never mark a task complete.
Firm C: Okafor Injury Group
The person to notify depends on the case and who works it, not on who created the task.
They distinguish between "FYI, handled" and "you need to act" notifications, and care a lot about getting this right and about getting notified about the agent's activity.
They like us to not call the provider too much or leave too many voicemails.
How the case-management system is structured
Our firms use a system shaped like Filevine(A CMS that PI Law firms use). You don't need Filevine itself; the sample data follows this model.
Projects: one legal matter each (one client, one incident), with a phase, an incident date, a team of firm staff with roles (Attorney, Case Manager, Paralegal, Intake), and linked contacts such as medical providers and insurers.
Contacts: people and organizations with phones, emails, fax numbers and notes. They are shared across projects and kept up by firm staff, so they can be stale, incomplete or contradictory.
Notes, tasks and comments: activity lives in each project's feed. A task is a note with an assignee, a due date and a completed flag. Any note or task can have a comment thread.
Mentions: people are notified by mentioning them. @user is a direct mention, usually read as "look at this". +@user is a lighter mention, often used for "FYI". Which one a firm expects, and for whom, varies by firm.
Documents: signed authorizations, letters and received records are attached to the project.
The agent is a user in each firm's system. Tasks are assigned to it, people mention it, and it posts as itself.
What you get
Download the supplementary materials: records-agent-takehome.zip. It contains:
The three firms, their staff, and how each firm describes its expectations.
Sample cases: clients, providers and contact details, some of which are incomplete or conflicting.
Sample incoming tasks across the three firms, with their comment threads, plus past outreach on those cases.
Stub functions for the outside world (fax, email, comment, case note, call, complete task) that only record what was called. No real integrations are needed.
A short primer on the case-management system's structure.
What we would like back
1. Working code that processes the sample tasks and shows the actions your agent takes. Any language and any model provider.
2. A short design write-up explaining your approach. Cover at least:
how you would onboard a new firm;
how a firm's requirements get added or changed later, and by whom;
how you make sure those requirements are actually followed.
3. Tests that give you confidence the system behaves as each firm expects.
Make whatever assumptions you need and write them down. If something is unclear, decide and explain why.
Follow-up
We will set up a call to walk through your submission together. During it we will add a new firm requirement and talk through how your design handles it.
