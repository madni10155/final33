# Vehicle Rental Manager

Manage vehicles, rental requests, availability, and rental return records.

**Group:** Muhammad Anns Gilani (01-134232-112) + Muhammad Madni (01-134232-127), BSCS-7 Section B
**Stack:** Python Flask (backend) + MongoDB (database, via PyMongo) + plain HTML/JavaScript with Tailwind CSS (frontend)

## What it does

Two kinds of users:

| Role | Can do |
| --- | --- |
| Customer | Register and log in, search vehicles (by text, type, and dates they are free), request a rental with a live price estimate, see their rentals, cancel a pending request |
| Admin | Dashboard with live numbers, add/edit/delete vehicles (set maintenance), approve or reject requests, record a return (date, condition notes), see all return records |

Business rules built in:

- **No double booking.** An approved rental blocks those dates. Two stays clash when one starts on or before the other ends *and* ends on or after the other starts (see `overlapping_rentals` in `app.py`). Pending requests don't block anyone, so an admin can choose between competing requests. When approving, the dates are checked again.
- Dates are whole days and both the first and last day count (10th to 12th = 3 days).
- **Late fee.** Each day returned after the end date costs 1.5x the daily rate (`LATE_FEE_MULTIPLIER` in `app.py`).
- A vehicle can't be deleted while it has pending or approved rentals.
- "Rented now" is worked out from approved rentals that cover today, so it can never get out of date.
- Passwords are hashed. Anyone who registers is a customer; admins are created only by `seed.py`.

## Database design (MongoDB collections)

| Collection | Fields |
| --- | --- |
| `users` | name, email (unique), passwordHash, role (`admin` or `customer`) |
| `vehicles` | make, model, year, type, plate (unique), dailyRate, status (`available` or `maintenance`) |
| `rentals` | userId, vehicleId, startDate, endDate, days, totalCost, status (`pending`, `approved`, `rejected`, `cancelled`, `returned`) |
| `returns` | rentalId (unique), returnedAt, lateDays, lateFee, conditionNotes |

## Run it on your computer

You need Python 3.10 or newer and a MongoDB database (either a free MongoDB Atlas cluster, or MongoDB installed locally).

### 1. Get a database

**Atlas (easiest, no install):** create a free cluster at mongodb.com/atlas, make a database user, allow your IP address, click *Connect > Drivers* and copy the connection string.
**Local:** install MongoDB Community Server and start it. The default address `mongodb://localhost:27017` then just works.

### 2. Set up the project

Open a terminal inside the project folder, then run these one at a time.

```
python -m venv venv
```
Creates a private folder called `venv` for this project's Python packages, so they don't mix with other projects.

```
venv\Scripts\activate
```
Turns that private environment on (Windows). On Mac/Linux use `source venv/bin/activate` instead. Your prompt will start with `(venv)`.

```
pip install -r requirements.txt
```
Installs the packages listed in `requirements.txt` (Flask, PyMongo and a couple of helpers).

### 3. Tell the app where your database is

Copy `.env.example` to a new file called `.env` and put your connection string after `MONGO_URI=`. If you use local MongoDB you can skip this step.

**Error `The resolution lifetime expired ... DNS operation timed out`?** An Atlas link (`mongodb+srv://`) is a *name* that has to be looked up in DNS first, and some networks (phone hotspots, hotels, campuses) have a DNS that never answers that lookup. Add this line to `.env`, which lets the app fall back to Google's and Cloudflare's DNS when your network's own DNS doesn't answer (the network's DNS is still asked first, so it can't make a working network worse):
```
DNS_SERVERS=8.8.8.8,1.1.1.1
```
Nothing changes if the line is missing. If it still fails, check that Windows isn't set to a *manual* DNS that your network blocks (Settings > Network > Wi-Fi > your network > DNS server assignment should say Automatic), or change network (normal Wi-Fi instead of the hotspot) and add your current IP in Atlas under *Network Access*.

### 4. Add starter data and start the server

```
python seed.py
```
Creates the admin account, a demo customer, and 9 vehicles (it skips anything that already exists, so it is safe to run twice).

```
python app.py
```
Starts the web server. Open **http://127.0.0.1:5000** in your browser.

Demo logins: `admin@rental.pk` / `admin123` and `customer@rental.pk` / `customer123`.

### 5. (Optional) Add lots of records

```
python seed_bulk.py
```
Adds 40 more vehicles, 60 customers and about 1,500 rentals with their return records (late fees included), so the dashboard, lists and search behave like a real business. The records follow the same rules as the app: approved rentals of one vehicle never overlap, past rentals are returned, a few are overdue, and vehicles in maintenance only have past rentals.

Options go after the command: `--rentals 5000` for a bigger load, `--check` to test the data against the rules, `--purge` to remove only what this script added (your own records stay). Customers created this way log in with their email and the password `customer123`; the script prints a few sample emails when it finishes. Running it again adds more records.

## Run the tests

```
pip install pytest mongomock
python -m pytest
```
The tests use `mongomock` (a pretend in-memory MongoDB), so they don't touch your real database. They cover logins and roles, vehicle rules, the double-booking rule, late fees, and what each role is allowed to see.

## Sharding (spreading the data over 2 servers)

**The idea.** One library branch can only hold so many books. When it fills up you open a second branch and decide which books go where. Sharding does the same for a database: the data is split between servers called *shards*, and a *router* hides the split, so the app still talks to "one database".

**This project uses exactly 2 shards.** The local cluster has 4 kinds of servers:

| Server | Job | Is it a shard? |
| --- | --- | --- |
| `shard1` (replica set `shard1rs`) | holds half of the data | yes |
| `shard2` (replica set `shard2rs`) | holds the other half | yes |
| `configsvr` | keeps the map of which data lives on which shard | no |
| `mongos` | the router the app connects to (`localhost:27017`) | no |

**What is sharded, and why.** Only `rentals` is sharded, with the shard key **hashed `vehicleId`**.

- `rentals` is the one collection that grows without limit. `users` and `vehicles` stay small, and `returns` gets one record per finished rental and needs a unique `rentalId`, so they stay on one shard.
- *Hashed* means MongoDB runs the vehicle id through a scrambling function, so vehicles (and their bookings) spread evenly over the 2 shards.
- Every booking of one vehicle lands on the same shard. The double-booking check (`overlapping_rentals`) always filters by `vehicleId`, so the router sends it to **one shard only** and it never needs data from both. That is why the rule keeps working unchanged.
- The trade-off: "My rentals" filters by customer, not by vehicle, so the router asks both shards and merges the answers. It is indexed on each shard, so it is still fast.
- Limit to know about: there are only a few dozen distinct vehicles, so one extremely busy vehicle can't be split across shards. That is fine here and is the honest trade-off of this key.

MongoDB Atlas free clusters (M0) **cannot** be sharded (sharding starts at the paid M30 tier), so the 2 shards run on your own computer with Docker. The app code is the same either way; only `MONGO_URI` changes.

### Steps (Windows, Docker Desktop installed and running)

```
cd sharding
docker compose up -d
```
`cd sharding` moves into the `sharding` folder. `docker compose` is Docker's tool for starting several servers described in one file (`docker-compose.yml`). `up` creates and starts them. `-d` means "detached": keep running in the background so the terminal stays free. The first run downloads the `mongo:7` image, which takes a few minutes.

```
docker compose logs cluster-init
```
Shows what the one-off setup helper did. Wait until the last line says `cluster ready`. (`logs` prints a service's messages; `cluster-init` is the helper that starts the replica sets and adds the 2 shards.)

```
cd ..
```
Goes back to the main project folder. Now open `.env` and make this the only active `MONGO_URI` line (put a `#` in front of the Atlas one to keep it for later):
```
MONGO_URI=mongodb://localhost:27017
```
This points the app at the router. It is a new, empty database, so the next commands fill it:

```
python shard_setup.py
```
Turns sharding on for `rentals` (enableSharding, a hashed index on `vehicleId`, shardCollection with 4 starting chunks, 2 per shard). Run it **before** loading data so the data is spread from the first insert. It is safe to run twice.

```
python seed.py
python seed_bulk.py --rentals 3000
```
`seed.py` creates the admin, the demo customer and 9 vehicles. `seed_bulk.py` adds the bulk records (3,000 rentals here, so the split is easy to see).

```
python shard_status.py
```
Prints the 2 shards, the shard key, chunks and documents per shard, and which shard answers each kind of query. The routing part looks like this (example output):
```
HOW QUERIES ARE ROUTED
  Availability check for ISB-1207 (what the app runs on every request)
      plan   SINGLE_SHARD  ->  asks: shard2rs
  'My rentals' for one customer (no vehicleId, so every shard is asked)
      plan   SHARD_MERGE  ->  asks: shard1rs, shard2rs
```

Then start the website as usual with `python app.py`.

To stop or reset the cluster, run these inside the `sharding` folder:

| Command | Meaning |
| --- | --- |
| `docker compose stop` | pause the servers, keep the data |
| `docker compose up -d` | start them again |
| `docker compose down` | remove the servers, keep the data |
| `docker compose down -v` | remove the servers **and delete all data** (`-v` = also the volumes) |

To look inside with MongoDB's own shell:
```
docker compose exec mongos mongosh vehicle_rental --eval "db.rentals.getShardDistribution()"
```
`exec` runs a command inside a running server, `mongos` is which server, `mongosh` is MongoDB's shell, `vehicle_rental` is the database, and `--eval "..."` is the one command to run. It prints documents and data size per shard. Replace the quoted part with `sh.status()` for the cluster overview.

## Put it online

| Option | Link you get | Good for | Catch |
| --- | --- | --- | --- |
| **Railway** + Atlas (or Railway's own MongoDB) | permanent `https://...up.railway.app` | the link you submit or share (see *Option 4*) | billed by usage: the Free plan includes $5 of usage a month and can put idle apps to sleep, so check railway.com/pricing because plans change |
| **Render** (free web service) + Atlas | permanent `https://...onrender.com` | the link you submit or share | sleeps after 15 minutes without visitors, so the first visit takes about a minute; it uses Atlas M0, which can't be sharded |
| **Cloudflare Quick Tunnel** | temporary `https://...trycloudflare.com` | showing your own computer's 2-shard cluster live | only works while your computer and the two command windows stay open; the link changes every time |

Cloudflare Pages can't run this app (it hosts static files only), and PythonAnywhere's free plan can't connect to Atlas.

### Option 1: Render + Atlas

1. **`admin123` must go before the site is public.** Everyone on the internet can reach the login page. You don't need to touch the database from your own computer: in step 4 you type an admin password into Render (`ADMIN_PASSWORD`) and the site applies it when it starts. On a brand-new Atlas database the site also **creates** the admin account (`admin@rental.pk`) with that password, so you never need to run `seed.py` against Atlas just to be able to log in. (If you can reach Atlas from your computer you can use `python change_password.py admin@rental.pk` instead.)
2. **Atlas.** In *Database Access*, add a new database user with an auto-generated password (read and write to any database). In *Network Access*, add `0.0.0.0/0` ("allow access from anywhere"), because Render's address changes. Then *Connect > Drivers* and copy the connection string, replacing `<password>` with the new one.
3. **GitHub.** Create a new repository on github.com. Drag in the files from the *extracted zip folder* (never your working folder: it contains `.env` with your password and `venv`). Commit.
4. **Render.** Sign up at render.com with GitHub. *New > Blueprint*, choose your repository, it asks for two values: paste the connection string into `MONGO_URI`, and type a new admin password (8+ characters) into `ADMIN_PASSWORD`. Then *Apply*. After your first successful login you can delete `ADMIN_PASSWORD` in Render (*Environment*); the new password stays. The fleet starts empty: add vehicles from the *Vehicles* tab after logging in as `admin@rental.pk`, or (optional) put your Atlas string in a local `.env` and run `python seed.py` / `python seed_bulk.py` to load the demo data. If your Atlas password contains characters such as `@ : / ?`, replace each with its percent code (for example `@` becomes `%40`) inside `MONGO_URI`, or the site will say it could not start. `render.yaml` already holds the build command, start command (`gunicorn wsgi:app`), health check, secret key and the rest.
5. When the deploy turns green, open the `onrender.com` link. To update the site later, upload the changed files to GitHub and Render redeploys by itself.

### Option 2: Cloudflare Quick Tunnel (live demo of the sharded cluster)

1. Start the cluster and the site as in the Sharding steps (`MONGO_URI=mongodb://localhost:27017`, then `python app.py`).
2. Download `cloudflared-windows-amd64.exe` from github.com/cloudflare/cloudflared/releases/latest, rename it `cloudflared.exe` and put it in the project folder.
3. In a **second** Command Prompt window, in the project folder, run:
```
cloudflared.exe tunnel --url http://localhost:5000
```
`tunnel` starts a tunnel, `--url` says which local address to publish (your site on port 5000). After a few seconds it prints a `https://something.trycloudflare.com` link. Open it from any device. Press Ctrl+C to close the tunnel and the link stops working. Run `python change_password.py admin@rental.pk` first, because the link is public.

### Option 3: Vercel (free Hobby plan, personal use)

Vercel runs the Flask app as a serverless function and serves `public/` from its CDN. It needs three things that are already in this project: `pyproject.toml` (points Vercel at `wsgi:app`), `public/` (copy of the website files) and no `gunicorn`.

1. Put the project on GitHub (same as for Render) and make the Atlas database user + `0.0.0.0/0` access (Render steps 2).
2. vercel.com > sign up with GitHub > *Add New > Project* > import the repository. Vercel detects Flask by itself.
3. Open *Environment Variables* **before** deploying and add: `MONGO_URI` (Atlas string), `SECRET_KEY` (long random text, see below) and `ADMIN_PASSWORD` (a new admin password, 8+ characters). Vercel announces itself to the app, so the login cookie becomes https-only by itself. If you uploaded the *outer* folder to GitHub, set **Root Directory** (on the same import screen) to `vehicle-rental-manager`, because Vercel must see `pyproject.toml` at the top.
4. Deploy. Open the `.vercel.app` link and log in as `admin@rental.pk`.
5. If the page shows `The site could not start` followed by a reason, that is the real problem (for example `SECRET_KEY` missing, or Atlas *Network Access* not allowing `0.0.0.0/0`). Fix it, then redeploy.

Make a `SECRET_KEY` with `python -c "import secrets; print(secrets.token_hex(32))"` (prints 64 random characters). The site refuses to start online with the default key, because it is public in the code.

### Option 4: Railway

Railway builds the project into a container and runs it. It reads three files from this project, so there is nothing to configure by hand: `requirements.txt` (what to install, `gunicorn` included), `.python-version` (which Python) and `railpack.json` (the command that starts the site). `railpack.json` matters: without it Railway guesses `gunicorn main:app` for a Flask project, and this project has no `main.py` (the site lives in `wsgi.py`), so the deploy would crash. (There is no `railway.json` on purpose: Railway is phasing that file out and new services cannot use it, while `railpack.json` is the builder's own settings file.)

1. **Database.** Pick one:
   - **Atlas (free, same as Render):** do *Render* step 2 above (a database user, and `0.0.0.0/0` in *Network Access*) and keep the connection string. Railway's outgoing address is not fixed, which is why `0.0.0.0/0` is needed.
   - **Railway's own MongoDB:** in your Railway project click *+ New > Database > MongoDB*. Nothing to copy now: in step 4 you point `MONGO_URI` at it. It runs inside your Railway usage, so it uses your credit; Atlas does not.
2. **GitHub.** Same as Render step 3: upload the *contents* of the extracted folder, so that `railpack.json` and `requirements.txt` sit at the top level of the repository. If you uploaded the outer folder instead, set **Root Directory** to `vehicle-rental-manager` in the service's *Settings*.
3. **Railway.** Sign in at railway.com with GitHub, *New Project > Deploy from GitHub repo*, choose the repository. The first build starts by itself. Leave *Custom Start Command* in *Settings > Deploy* empty, because `railpack.json` already provides it.
4. **Variables.** Open the web service, then *Variables*, and add (each change redeploys):

   | Variable | Value |
   | --- | --- |
   | `MONGO_URI` | Atlas: your connection string. Railway MongoDB: `${{MongoDB.MONGO_URL}}` (the word before the dot must be the exact name of the MongoDB box on your project canvas) |
   | `SECRET_KEY` | long random text, see the `python -c ...` line above |
   | `ADMIN_PASSWORD` | a new admin password, 8+ characters; the site creates `admin@rental.pk` with it on the first start |
   | `DB_NAME` | `vehicle_rental` (optional, this is the default) |

   You do **not** need `COOKIE_SECURE` or `PORT`: Railway announces itself to the app (so the login cookie is https-only and the site refuses to start without a real `SECRET_KEY`), and Railway gives the app its port.
5. **Link and health check.** *Settings > Networking > Generate Domain* gives you the `...up.railway.app` link. Under *Settings > Deploy*, set **Healthcheck Path** to `/healthz`: Railway then waits for the site to answer before switching to the new version, and marks the deploy as failed (instead of green) if the site could not start.
6. Open the link and log in as `admin@rental.pk` with your `ADMIN_PASSWORD`. After the first login you can delete `ADMIN_PASSWORD`; the password stays. Add vehicles from the *Vehicles* tab.

If something is wrong:

| You see | Meaning and fix |
| --- | --- |
| Logs say `No module named 'main'` | Railway did not read `railpack.json` (it is not at the top of the repository). Fix the folder layout or *Root Directory*, or add a variable `RAILPACK_START_CMD` with the value `gunicorn wsgi:app --bind 0.0.0.0:${PORT:-8000} --workers 2 --threads 4 --timeout 60` |
| The page says `The site could not start` and a reason | That reason is the real problem, for example `SECRET_KEY` missing, a wrong `MONGO_URI`, or Atlas *Network Access* not allowing `0.0.0.0/0`. Fix the variable, Railway redeploys |
| A Railway error page such as `Application failed to respond` | Open *Settings > Networking* and check that the domain points at the port the site listens on (Railway sets `PORT`; do not set it yourself unless told to) |

**Without GitHub (command line).** Install Node.js, open a terminal *inside the project folder* (the one that contains `railpack.json`) and run:

```
npm install -g @railway/cli
```
Installs Railway's command-line program. `npm` is Node's package installer, `install` adds a program, `-g` means "for the whole computer, not just this folder", and `@railway/cli` is the program's name.

```
railway up
```
Uploads this folder to Railway and deploys it, and shows the build log. It signs you in the first time and offers to create a project. It skips everything in `.gitignore`, so your `.env` and `venv` are never uploaded.

```
railway domain
```
Gives the service its public `https://` link. Then set the variables from step 4 in the Railway dashboard, as above.

## Project layout

```
app.py                  all API routes and business rules
wsgi.py                 entry point for the online server (gunicorn wsgi:app)
render.yaml             Render settings: build, start command, health check, environment
railpack.json           Railway setting: the command that starts the site (gunicorn wsgi:app)
change_password.py      set a new password for a user (use it for the admin before going online)
seed.py                 starter data (admin, demo customer, 9 vehicles)
seed_bulk.py            lots of realistic records (--rentals, --check, --purge)
shard_setup.py          turns on sharding for rentals (2-shard cluster)
shard_status.py         shows how data and queries are spread over the shards
sharding/               docker-compose.yml + init script for the local 2-shard cluster
static/index.html       the one page
static/app.js           all frontend logic (no framework)
static/styles.css       compiled Tailwind CSS (works offline)
public/                 an exact copy of static/ for Vercel (run `python sync_public.py` after changing static/)
pyproject.toml          tells Vercel where the Flask app is (wsgi:app)
sync_public.py          copies static/ into public/
tests/test_api.py       backend tests
tests/test_bulk_and_sharding.py   tests for the bulk data and the sharding scripts
```

If you change the look of the app (Tailwind classes in `app.js`), rebuild the CSS with:
`npx tailwindcss@3 -i tailwind-input.css -o static/styles.css --minify`
then run `python sync_public.py` so the Vercel copy matches.

## API summary

| Method and path | Who | Purpose |
| --- | --- | --- |
| POST `/api/register`, `/api/login`, `/api/logout`; GET `/api/me` | everyone | accounts |
| GET `/api/vehicles` (`q`, `type`, `status`, `from`+`to`) | logged in | list and search, `from`+`to` hides booked vehicles |
| GET `/api/vehicles/<id>/bookings` | logged in | upcoming booked dates |
| POST, PUT, DELETE `/api/vehicles[/<id>]` | admin | manage vehicles |
| POST `/api/rentals` | customer | request a rental |
| GET `/api/rentals` | logged in | customers see their own, admins see all (`?status=`) |
| POST `/api/rentals/<id>/cancel` | customer | cancel own pending request |
| POST `/api/rentals/<id>/approve`, `/reject`, `/return` | admin | decide and close rentals |
| GET `/api/returns`, `/api/stats` | admin | return records, dashboard numbers |
