[README.md](https://github.com/user-attachments/files/36892015/README.md)
# Agent village

A pixel village that shows your AI agents. Each agent has its own room, where you can see its last run, its logbook and what is waiting for you.

## Run it on your NAS

1. Upload this whole folder to the place on your NAS where your other Docker projects live.
2. In the UGOS Docker app, go to Project > Create and name it `agent-village`.
3. Set the storage path to this folder, and use `docker-compose.yml` from it.
4. Start the project and open `http://YOUR-NAS-IP:8095`. Away from home, use the NAS's Tailscale address.

With a terminal, `docker compose up -d` in this folder does the same.

**Keep it private.** There is no login, so don't forward port 8095 on your router or give it a public address.

## What is in this folder

| File | What it does |
|---|---|
| `docker-compose.yml` | Tells Docker how to run the village |
| `server.py` | Serves the page and stores the records (Python, no extra packages) |
| `public/index.html` | The village itself |
| `seed.json` | The first residents, used only when the database is empty |
| `data/` | Created on the first start: the database and the secret token |

Never upload `data/` to GitHub. Do back it up, because all your residents and logbooks are in it.

## Update it

- **New look:** replace `public/index.html` and refresh the page.
- **New server:** replace `server.py` and restart the container.

Your records stay in `data/`.

## Let an agent report

Agents need the token from `data/token.txt`:

    curl -X POST http://YOUR-NAS-IP:8095/api/report \
      -H "Authorization: Bearer YOUR-TOKEN" -H "Content-Type: application/json" \
      -d '{"agent":"mailbot","text":"Archived 5 mails.","stats":[{"label":"Archived","value":5}],"todos":[{"id":"pepper","text":"Check this mail"}]}'

- An agent the village doesn't know yet gets a new room.
- `GET /api/paused/mailbot` says whether you paused an agent. The agent has to check this itself before it runs.

## If it doesn't start

- **"can't find" or "is a directory" in the log:** the storage path is wrong. Delete the project and any empty `server.py` or `seed.json` folders that Docker made, then try again with the right folder.
- **Port already in use:** change `"8095:8095"` to `"8096:8095"` in `docker-compose.yml` and open port 8096.
