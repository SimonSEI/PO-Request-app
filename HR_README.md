# HR

The **HR** tile on the dashboard (under *People & admin*) opens `/hr`. It has two sides.

## Who sees what

| Who | Employee side | Admin side |
|---|---|---|
| Every staff login (office, admin, technician) | ✅ their own information only | — |
| HR admins | ✅ | ✅ |
| Property managers | — | — |

**HR admins** are:
- every login with the `admin` role;
- usernames in the `HR_ADMINS` Railway variable (comma-separated, e.g. `simon,beatriz`);
- people added in HR → Admin → *Settings & audit* → *HR admins*.

Until anyone is named in that list or in `HR_ADMINS`, every **office** login is an HR admin, so HR
works on day one. Naming the first HR admin narrows the admin side to the list (the person who adds
it is added too). Everyone else only ever gets the employee side, and the admin API answers 403.

Employees never see pay, private HR notes, the termination reason, hidden documents, or why a
coworker is out (coworkers see "Out", not "Sick").

## Employee side

- **Home**: time-off balances, announcements, upcoming time off, who's out today, and reminders
  (documents to acknowledge, missing emergency contact, a certification that is expiring).
- **Time off**: request vacation, sick, personal, bereavement, jury duty or unpaid time (half days
  too). Weekends and company holidays aren't counted. A request that crosses New Year is split so
  each calendar year's days come out of that year's balance. HR admins get an email; the employee
  gets one when it's decided. Pending or future approved time off can be cancelled.
- **My profile**: phone, personal email, address, shirt size, emergency contact. Job details are
  read-only. Shows licenses/certifications and reviews or recognition HR chose to share.
- **Documents**: company policies and the handbook (with *I have read this* acknowledgement) and
  personal documents HR shared (pay stubs, tax forms, signed paperwork).
- **Ask HR**: questions or concerns. *Confidential* ones are only visible to HR admins and are not
  copied into emails.
- **Directory**: name, title, department, work email and phone of current staff.

## Admin side

- **Overview**: headcount, time off waiting for approval (approve/deny in one click), who's out
  this week, onboarding/offboarding progress, birthdays and work anniversaries in the next 30 days,
  certifications expired or expiring within 60 days, missing emergency contacts.
- **Employees**: add, search, edit. Each record has Details (contact, job, manager, employment type,
  pay type and rate, PTO/sick allowance, private notes), Time off, Documents, Certifications,
  Notes & reviews (private or shared with the employee), Checklists, and Login & status.
  - *Add employee* can create their Office App login and email them a link to set their password.
  - *Create records* can import office staff only, or every staff login that lacks a record.
    Placeholder accounts (`tech1`–`tech5` / Tech One–Tech Five) are skipped. Start date can be left
    blank when it is not known.
  - *End employment* records the last day and reason, cancels pending time off, adds the
    offboarding checklist and can turn off their login (which also signs out their devices).
  - *Rehire* brings a former employee back with a fresh onboarding checklist.
  - *CSV* downloads every employee record with balances.
- **Time off**: every request by status and year, add time off for someone, and everyone's balances.
- **Documents**: company documents, who has and hasn't acknowledged each one.
- **Requests**: reply to HR requests (the employee is emailed) and close them.
- **Announcements**: post (optionally pin and email everyone).
- **Settings & audit**: HR admins, the company holiday calendar (2027 is preloaded), and an audit
  trail of every change (pay changes show old → new).

Balances: PTO (vacation + personal) and sick days are per calendar year, set per employee
(defaults 10 and 5). Days in each calendar year count against that year's balance. Company
holidays and weekends are not charged. Bereavement, jury duty and unpaid don't use either balance.

## Email

HR sends mail through the Office App's normal mail (Microsoft 365 from PO@, or SMTP), the same as
the tech setup links. Links point at `OFFICE_APP_URL`. Nothing in HR fails if mail isn't set up.

## Data

Tables in the main database, all starting `hr_`: `hr_employees`, `hr_leave`, `hr_documents`,
`hr_acks`, `hr_certs`, `hr_announcements`, `hr_requests`, `hr_notes`, `hr_checklist`, `hr_admins`,
`hr_audit`, `hr_holidays`. Uploaded files are in `DATA_DIR/hr_files` (on the volume, so they survive deploys).
Don't store Social Security numbers or medical details in HR.

The old **Time-Off Log** (`timeoff.py`, for OpenClaw) is unchanged and still switched off.

## Sign-in changes that came with HR

- Sign in with your **username or work email**. There's a Show button on the password.
- **Keep me signed in** (ticked by default) keeps you signed in for 30 days of not using the app;
  unticked, 24 hours idle.
- **Forgot password?** takes an email or username and emails a one-hour link (it never says
  whether an account exists). Choosing the new password signs you straight in. Before this, the
  reset email never sent at all.
- **Change password** is in the account menu (top right of the dashboard) and on the dashboard.
- Changing your password, or HR turning off a login, signs that account out on its other devices
  within about five minutes.
- After signing in you go back to the page you were trying to open (e.g. `/hr`).

Code: `hr.py` (API), `hr_page.py` (page), `auth_pages.py` (password pages), wired up in `app.py`
with `init_hr(...)`. Tests: `python -m unittest tests.test_hr -v`.
