# Document approval with two demo people (Group C2)

Two approvals by two different top-3 contributors promote a document from
`ai_draft` to `community_verified`.

## 1. Get a document id

```bash
TOKEN=$(.venv/bin/python scripts/dev_token.py 2>/dev/null | tr -d '\n')
curl -s -H "Authorization: Bearer $TOKEN" http://localhost:3001/api/v1/documents | .venv/bin/python -m json.tool
```

Pick an `ai_draft` document id from the list.

## 2. Make a token for each demo person

Local demo users exist for `priya@omnirag.local`, `arjun@omnirag.local` and
`divya@omnirag.local`. If `.env` uses the Docker hostname `mongodb`, set the
host address (MongoDB is published on port 27017):

```bash
MONGODB_URI='mongodb://localhost:27017/omnirag?directConnection=true' \
  .venv/bin/python scripts/dev_login_token.py --email priya@omnirag.local
```

For a demo person with no local user row yet (for example Sam Wilson), create
the row in the same command:

```bash
MONGODB_URI='mongodb://localhost:27017/omnirag?directConnection=true' \
  .venv/bin/python scripts/dev_login_token.py \
  --email sam@omnirag.local --name "Sam Wilson"
```

The script refuses to run when `NODE_ENV=production`.

## 3. Approve as the first person

```bash
TOKEN_A=$(MONGODB_URI='mongodb://localhost:27017/omnirag?directConnection=true' \
  .venv/bin/python scripts/dev_login_token.py --email priya@omnirag.local 2>/dev/null)
curl -s -X POST -H "Authorization: Bearer $TOKEN_A" \
  http://localhost:3001/api/v1/documents/DOCUMENT_ID/approve | .venv/bin/python -m json.tool
```

You should see `approvals_received: 1` and `verified: false`.

## 4. Approve as a second, different person

Use a second person who is also in the document's top-3 contributors. For the
Priya Sharma document that is Divya Rao:

```bash
TOKEN_B=$(MONGODB_URI='mongodb://localhost:27017/omnirag?directConnection=true' \
  .venv/bin/python scripts/dev_login_token.py --email divya@omnirag.local 2>/dev/null)
curl -s -X POST -H "Authorization: Bearer $TOKEN_B" \
  http://localhost:3001/api/v1/documents/DOCUMENT_ID/approve | .venv/bin/python -m json.tool
```

You should see `approvals_received: 2`, `verified: true` and
`trust_tier: community_verified`.

## Expected refusals

- Same person twice: HTTP 409 with `ALREADY_APPROVED` and message
  "User has already approved this document".
- A user who is not in the top-3 contributors (for example your own Google
  account when it is not a contributor): HTTP 401 with message
  "Only the top-3 contributors may approve this document.".

## Reading before approving

`GET /api/v1/documents/{id}` returns the full document text and the list of
approvers with names. In the app, open **Documents**, click **Read** on a
document, read the text and approvals, then click **Approve** there.
