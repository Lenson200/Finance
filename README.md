# Finance
a proposed multi-user, multi-currency personal finance management application designed to help individuals and families manage their money through automation, offline access, and 
a simple user interface.
The goal is to build a secure, scalable financial platform that starts with essential money management features and can eventually grow into a subscription-based product.
The application will provide:

Dashboard: View total net worth, income, expenses and spending.

Multiple accounts: Manage bank accounts, cash, savings and credit cards.

Transactions: Record income, expenses and transfers.

Multi-currency: Support QAR, KES, USD, EUR, GBP and other currencies.

Automation: Import bank statements, categorize transactions and detect duplicates.

Offline access: Record transactions without an internet connection and synchronize later.

Budgets: Create spending limits and monitor expenses.

Savings goals: Track savings targets and contributions.

Debt management: Track loans, balances and repayments.

Reports: Analyze spending, income and financial progress.

Shared workspaces: Allow families or multiple users to manage shared finances.

Future features: Receipt scanning and an AI financial assistant.
 Technology stack
Component

Technology

Programming language

Python 3.13

Backend

Django

API

Django REST Framework

Database

PostgreSQL

Frontend

Django Templates

Styling

Tailwind CSS

Interactivity

HTMX + Alpine.js

Charts

Chart.js

Offline storage

IndexedDB

Offline support

Progressive Web App (PWA)

Background tasks

Celery + Redis

API documentation

OpenAPI

Testing

Pytest

Deployment

Google Cloud Run

Database hosting

Google Cloud SQL
ystem architecture
The application will use a modular monolithic architecture.

Its main components will be:

User management: Registration, authentication and profiles.

Workspace management: Personal and shared financial environments.

Accounts: Bank accounts, wallets and credit cards.

Financial ledger: Accurate financial transaction recording.

Currency engine: Exchange rates and currency conversion.

Transaction management: Income, expenses and transfers.

Automation: Bank imports and automatic categorization.

Synchronization: Offline transaction storage and synchronization.

Financial analytics: Budgets, reports and savings.

Audit and security: Permissions and financial activity tracking.

5. Database design
The database will use PostgreSQL and include these principal models:

Model

Purpose

User

User authentication

Workspace

Personal or shared financial environment

Membership

Workspace roles and permissions

Currency

Supported currencies

ExchangeRate

Historical exchange rates

Account

Bank and cash accounts

Category

Income and expense categories

Transaction

Financial transactions

JournalEntry

Accounting records

JournalLine

Debit and credit entries

Budget

Spending limits

SavingsGoal

Savings targets

Loan

Debt management

RecurringRule

Repeating transactions

Receipt

Receipt storage

BankConnection

Bank integrations

ImportedTransaction

Imported bank activity

SyncDevice

Registered devices

SyncOperation

Offline synchronization

AuditEvent

Financial activity history

Important architectural decision: The double-entry ledger will be the single source of truth for financial balances and reports.

This ensures accurate accounting and prevents problems such as counting credit-card repayments or transfers as additional expenses.

6. Offline and automation functionality
Knowcents should work even without internet access.

The process will be:

User records a transaction.

Transaction is saved locally in IndexedDB.

Transaction receives a unique UUID.

When internet returns, the application sends it to Django.

Django validates and processes the transaction.

The ledger is updated.

The device receives synchronization confirmation.

The web client caches its static application shell and the authenticated
transaction-entry page, stores offline entries in IndexedDB, and uses Background
Sync where available (with an online-event/manual-sync fallback elsewhere).
Only static assets and transaction entry are cached; transaction history and
other API responses are never cached. Open transaction entry once while online
before relying on it offline. Offline entries keep their account, date, and
exchange-rate snapshot; foreign-currency entries without a saved quote cannot
be queued. The server validates every entry when syncing.

Each queued transaction carries a UUID idempotency key. Retrying the same
payload returns the existing posting rather than creating another ledger entry.
If the key conflicts with different transaction data or the server rejects an
entry, it remains in a visible review state instead of being silently dropped.
Offline queue data and the cached transaction-entry page are stored on the
device; sign-out clears the cached page, while unsynced entries remain associated
with their original user and are not submitted for another signed-in user.

## Timezones and transaction dates

The browser's IANA timezone is detected and saved per user. Django activates that
timezone for local UI rendering and transaction date entry, while date/time
values are stored as timezone-aware instants. A shared workspace's configured
timezone remains the reference for shared reporting, so one member traveling
does not shift another member's report dates.

Completed income, expense, and transfer transactions cannot be dated in the
future. Future dates are reserved for planning features such as budgets, bill
due dates, savings targets, scheduled payments, and investment maturity.
Features marked Planned are policy guidance only and are not yet recordable.

Automation will be introduced progressively:

CSV and bank statement imports.

Automatic duplicate detection.

Smart transaction categorization.

Bank API integrations where supported.

Receipt scanning and intelligent categorization in later releases.

7. First user-facing release
The initial template-based release includes email registration and login, a private
personal workspace created at signup, shared workspace setup, and a workspace-aware
dashboard.

First-party Django applications live under `apps/` (`users`, `workspaces`,
`accounts`, `categories`, `transactions`, and `dashboard`). Shared browser
behavior is kept in `apps/dashboard/static/js/main.js`; templates provide
structure and data attributes rather than inline JavaScript.

Sprint three adds six simple destinations (Home, Activity, Accounts, Reports,
Goals, and More), owner-controlled workspace settings, and a currency catalog
seeded with QAR, KES, USD, EUR, and GBP. Add further currencies through Django
admin when needed. Accounts retain their original currency; opening balances
are converted with a cached (24-hour) quote from `open.er-api.com`, while
transaction rates are saved at posting time and used for reporting-currency
totals. If a current quote is unavailable, foreign-currency account creation
fails clearly rather than guessing.
Choose the workspace reporting currency before entering opening balances or
transactions; it is locked afterward so historical conversions remain consistent.
Income, expense, and transfer postings create balanced, immutable double-entry
journal entries. Credit-card purchases increase the card liability, while
repayments are transfers and do not inflate expense totals. Categories,
recent-transaction suggestions, reusable quick-entry templates, and account CSV
export are available in the interface. Expense refunds can link to their
original expense and reduce reported expenses rather than appearing as income.
The interface uses a navy, teal, and soft-white palette with a floating
four-action transaction menu and expandable starter category groups.

Account list entries open an account detail page showing its opening balance,
current balance, reporting-currency equivalent, and transaction history. The
history can be searched and filtered by type and date range, and exported as
CSV. The account list can also be searched and filtered by type and currency.
Transaction History is read-only; recording is on a separate page reached from
the add button or the Record transaction action. Recent transaction suggestions
and category options are limited to the currently selected transaction type.

Shared workspaces use account-level access grants: workspace membership alone
does not reveal an account or its transactions. The account creator and
workspace owners receive access by default; other members need an explicit
view or transaction-writing grant from Account management in Settings.
Owners can use Share workspace to invite an existing Knowcents account by its
exact email address. Invitations appear in the recipient's Workspace invitations
page, expire after seven days, and require acceptance; they are not emailed.
The response does not disclose whether an address is registered. Owners can
cancel an invitation by entering the same address, or remove a member and revoke
their account grants. Personal workspaces cannot be shared. Members can see
shared workspace information, and owners can access accounts created there;
profile photos and personal profile pages remain private.
Transaction history, account lists, exports, reports, and balances use those
grants. A transfer is visible from a shared side while an unshared account's
identity remains private; posting a transfer requires write access to both
accounts.

### Knowcents AI

The separate `apps/ai_api` Django app provides the Knowcents AI interface and
the bearer-token endpoint `POST /ai/api/ask/`. Each user supplies their own
OpenAI API key for each request; Knowcents does not save it. OpenAI API billing
is separate from ChatGPT plans, and charges apply to the key owner's account.
Set a provider-side spending limit as well. The server may optionally configure
`OPENAI_MODEL` (default `gpt-4.1-mini`) and `AI_DAILY_TOKEN_LIMIT` (default
10,000); no server-wide OpenAI API key is used.

Questions are sent to OpenAI. Financial tools are disabled by default; users
must opt in under AI settings before account data can be sent. Tools use the
selected workspace membership and account grants, and send only account types,
balances, currencies, transaction dates, amounts and categories, not account
names, descriptions or profile details. User-entered questions can themselves
contain sensitive information. Model responses use `store: false`; Knowcents
does not save conversation history. Consult OpenAI's current data handling
terms before enabling this feature.

The assistant can calculate fixed-rate loan estimates and savings contributions,
explain financial terms, and summarize permitted balances, recent transactions
and spending. Live stock prices, news, portfolio holdings and investment
comparisons are unavailable; external banking, document and economic integrations
are not configured. AI output is educational and should be checked.

AI settings let each user create, replace or revoke a bearer token. Copy it at
creation: only its hash is stored. The token grants access only to the AI API
with that user's workspace permissions, privacy preference and daily allowance.
For example, send a JSON object with `workspace_id` and `question` to
`/ai/api/ask/` using `Authorization: Bearer <token>` and the user's OpenAI
key in the `X-OpenAI-API-Key` header over HTTPS. Do not hardcode keys or log
that header. The Knowcents token and OpenAI key are different credentials.
Per-user usage counts provider-reported input and output tokens across tool
calls and resets at midnight UTC. Before a model
request, input tokens and a maximum output allowance are reserved atomically;
an interrupted request can retain its reservation for that day. A usage warning
is delivered through the System and synchronization notification preference.

The Overview emphasizes available balance (bank, cash, and mobile-money
balances less short-term debt), with long-term debt shown separately. Savings
are not included in available balance. Income, spending, and cashflow
charts can be filtered by preset or custom date ranges, with recent transactions
below. Home remains a separate dashboard with the classic Net worth, Income
this month, and Expenses this month summary cards. Bills & payments is a
planned-feature placeholder for recurring payments, future payments, and
budgets; it does not yet schedule or record them.

## Savings goals and financial analytics

Users can create workspace-scoped savings goals with a name, category, target
amount, current savings, target date, and daily, weekly, or monthly contribution
pace. Goal cards include local illustrations, progress, the remaining amount,
and a suggested contribution based on the time left. Reaching 75% or completing
a goal produces an in-app message and progress celebration. Goals are private
to their creator and track manually entered savings; they do not move funds or
change account balances.

Expense entries can be classified as planned, unplanned, emergency,
unavoidable, or unsure. Reports provide week, month, year, and custom date
ranges, an expense-category filter, currency-converted income and expense
summaries, net savings, six-month cashflow, goal progress, intent totals, and
smart insights. The total-balance card compares accessible-account balances
with the previous period; selecting an expense category does not change income
or total balance. Refunds reduce their original expense category, and
refund-only categories do not create negative chart widths.

Reports can be downloaded as CSV in summary, expense, income, savings/goals,
and transaction formats. PDF and XLSX downloads are not currently available.

The Overview uses a responsive navy navigation shell with compact text links
and a minimal active indicator, a clear workspace switcher,
available-balance hero card, short-/long-term debt summary, and period income
and expense cards. Its combined cashflow chart compares income and expenses
across the selected date range in a smooth, server-rendered line/area graph,
with top spending categories, concise insights, recent transactions, and
upcoming-payment planning shortcuts. Sidebar navigation controls use a compact
desktop layout while remaining touch-friendly on mobile. Home retains the Net
worth, Income this month, and Expenses this month cards.

Workspace settings offer browser-native suggestions for valid IANA reporting
timezones while retaining server-side timezone validation. The Overview search
can find accessible account names and types, transaction descriptions/kinds/
categories, workspace categories, the signed-in user's own goals, the active
workspace name, and app pages. Search results respect account-sharing grants;
private account names and other members' goals are not indexed for the user.

## In-app notifications

The notifications app defines event types for financial alerts, bill reminders,
transactions, budgets, savings goals, insights, workspace collaboration,
recurring transactions, security, and synchronization. The in-app centre has
an unread badge, category filters, mark-read actions, and per-category
preferences. Implemented triggers currently cover recorded transactions,
goal milestones at 25%, 50%, 75%, and 100%, user-defined large-transaction
alerts, and account-specific low-balance threshold crossings.

Account-linked notifications are sent only to users with an explicit grant to
the relevant account, and the centre rechecks current grants before showing
them. Workspace membership alone does not grant account notification access.
Scheduled-notification publishing has a helper but no scheduler is configured.
Bill reminders, budget and insight triggers, security and sync events, and
external email, SMS, or push delivery are future work.

Settings integration: Notifications is a dedicated Settings tab alongside
Workspace and Account management. Category preferences are personal for each
workspace member, while financial alert rules respect account access grants.

## Password recovery and account security

Users can request a password reset email from the sign-in page. The response is
generic for known and unknown addresses, reset links expire after one hour, and
resetting a password revokes all trusted devices. Users can also change their
password while signed in.

The Security Settings tab provides optional authenticator-app TOTP two-step
verification. Enrollment uses a QR code or manual key and provides ten
single-use recovery codes. TOTP codes cannot be reused, and verification is
limited to ten failures per account and client address per 15-minute window.
Trusted devices bypass the authenticator step after password verification for
30 days; users can revoke devices individually or all at once. Device tokens
are stored hashed. Device counts are not capped yet; a configurable per-account
limit is planned for later.

Development sends reset emails to the console. Production must configure the
`DJANGO_EMAIL_HOST`, `DJANGO_EMAIL_USER`, `DJANGO_EMAIL_PASSWORD`,
`DJANGO_DEFAULT_FROM_EMAIL`, and related SMTP environment variables. Authenticator
secrets are encrypted at rest. Set `DJANGO_MFA_ENCRYPTION_KEY` to a generated
Fernet key and keep it backed up; if omitted, the key is derived from
`DJANGO_SECRET_KEY`, and rotating that key without re-encrypting enrolled
secrets prevents verification. If authenticator verification becomes
unavailable, restore the original `DJANGO_MFA_ENCRYPTION_KEY` (or the original
`DJANGO_SECRET_KEY` if no dedicated MFA key was used) and restart the server.
Changing between a dedicated key and the derived key also prevents decryption.
Alternatively, an unused recovery code can be used to sign in, disable
two-step verification with the account password, and enroll again. Recovery
codes are single-use; do not reset accounts or replace keys without a recovery
plan. If neither the original key nor a recovery code is available, an
administrator must verify the user's identity before resetting MFA.

## Profile and identity status

The Profile page lets users change their first and last name and upload a
JPG/JPEG, PNG, or WebP profile photo up to 5 MB. Email is read-only until an
email-change verification flow is implemented. Profile navigation links to
current account, notification, finance, and security settings; features that
are not implemented are marked unavailable.

Identity verification is not currently self-service. Accounts are unverified
by default; a staff administrator records the verification timestamp only
after checks are completed. The signed-in user's compact identity card appears
at the top of the sidebar, with a green verified tick and status only when the
staff-controlled verification timestamp exists.

Profile photos are stored outside public `MEDIA_ROOT` in
`DJANGO_PRIVATE_PROFILE_ROOT` (default: `private-profile-media/`) and served
only through the authenticated `/profile/image/` endpoint for the signed-in
user. Configure persistent private storage for production; do not expose this
directory through a static or media server. The profile editor can replace or
clear the current photo without generating a public image URL.
