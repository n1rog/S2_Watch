# S2 Watch network server

S2 Watch's own server for messages between S2 Watch users: a Cloudflare Worker with a D1
database, on Cloudflare's **free plan**. One person, the network's administrator, sets it up
once. Members only need its address.

- **It can't read messages.** Each copy of S2 Watch encrypts a message for its recipients and
  signs it before sending. The server only stores who sent what to whom, and when, until the
  message is collected; then it deletes it.
- **No passwords.** Every request is signed with the sender's own key. The administrator
  approves each member and can revoke anyone.
- **Free, always.** Workers and D1 on the free plan don't ask for a card and never bill: at a
  daily limit (100,000 requests, 100,000 rows written) they stop until 00:00 UTC. The server
  also protects the limits itself:
  - It tells S2 Watch to check in less often as the limits come closer: every 2 minutes,
    then 5, then 10.
  - It stops accepting new messages at 95% of a limit.
  - A message is at most 64 KB, each member can send 200 a day, and the network holds 100
    members.
  - Messages are deleted once collected, or after 30 days.
- **Never switch the account to "Workers Paid"**, even if Cloudflare suggests it. That is the
  only way this could ever cost money. Use only Workers and D1; R2, for instance, asks for a
  card even on its free tier.

## Setting it up (once, about 15 minutes)

You need a free Cloudflare account (https://dash.cloudflare.com/sign-up) with two-factor
sign-in turned on (https://developers.cloudflare.com/fundamentals/user-profile/2fa/): whoever
controls the account controls the network. You also need Node.js 20 or later
(https://nodejs.org/en/download; Ubuntu's own package is too old). Run these from this
`server` folder:

1. Sign in to Cloudflare:

       npx wrangler login

2. Create the database:

       npx wrangler d1 create s2-watch-network

   It prints a `database_id`. Put it in `wrangler.toml` in place of
   `REPLACE-WITH-YOUR-DATABASE-ID`.

3. Create the tables:

       npx wrangler d1 execute s2-watch-network --remote --file=schema.sql

4. Choose a setup code. Only you use it, once, to become the administrator, so make it long
   and random. Store it as a secret, not in a file:

       npx wrangler secret put SETUP_CODE

5. Deploy:

       npx wrangler deploy

   It prints the server's address, e.g. `https://s2-watch-network.<your-name>.workers.dev`.

6. Become the administrator. In your S2 Watch:
   - Open **Configuration → S2 Watch Network…**, tick **Connect to the S2 Watch network**,
     and enter the address.
   - Click **Request to Join…** and enter the setup code.
   - The status says *Connected (administrator)*, and **Administer Network…** appears.

   The setup code works only while the network has no administrator.

7. **Export Keys…** in the same window, and keep the file and its passphrase safe. Your keys
   aren't in S2 Watch's backups.

8. Give members the address. They request to join from their S2 Watch and read you their
   **station code**. Compare it with the code shown in **Administer Network…** before you
   approve them. Approve only the keys you compared: if someone asks again in the member's
   name meanwhile, the server refuses and you compare the new code.

## If the administrator's keys are lost

Without them nobody can approve members. Make yourself administrator again from this folder
(with your own call sign in place of `N0CALL`):

    npx wrangler d1 execute s2-watch-network --remote --command "DELETE FROM members WHERE call = 'N0CALL'"

If you no longer know the setup code, set a new one with `npx wrangler secret put SETUP_CODE`
and `npx wrangler deploy`. Then **Request to Join…** with the setup code, as in step 6: it
works again because the network has no administrator. Members keep their membership. Messages
waiting for your old keys can't be read and are deleted after 30 days.

## Updating the server

When a new S2 Watch release changes the server, run from this folder:

    npx wrangler d1 execute s2-watch-network --remote --file=schema.sql
    npx wrangler deploy

`schema.sql` only adds what is missing, so running it again is safe.

## Trying it on one computer

`dev/dev_server.mjs` runs the same server code locally, with a SQLite file in place of D1.
It needs Node 22.13 or later and no Cloudflare account:

    SETUP_CODE=test node dev/dev_server.mjs 8787 network.db

Then use `http://127.0.0.1:8787` as the server address. S2 Watch's tests use it too
(`tests/test_network.py`, which runs when Node is installed or `S2_NODE` names it).

## What the server stores

| Table | Holds |
|---|---|
| `members` | Call sign, optional name and note, the public halves of the member's keys, status (pending, approved, refused, revoked), last seen; for a request waiting, a keyed hash of the internet address it came from (to limit each address to 3 waiting requests), cleared once decided. Refused requests are forgotten after 30 days |
| `messages`, `deliveries` | Encrypted messages until each recipient collects them (30 days at most) |
| `sends` | Each member's messages sent today, for the daily limit |
| `usage` | The day's estimated use, sampled on about one request in ten |
| `settings` | Whether the administrator has paused the network; the random key for the address hashes |
