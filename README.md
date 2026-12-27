# Agent village

A pixel village that shows your AI agents. Each agent has its own room, where you can see its last run, its logbook and what is waiting for you.

## How it fits together

You edit on GitHub. GitHub tests each change and builds it into a Docker package. Your NAS downloads the new version when you redeploy the project.

## First time

1. Upload everything in this folder to a private GitHub repo named `agent-village`, including the hidden `.github` folder.
2. Under Actions, wait until "Build package" is green.
3. On your GitHub profile, open Packages > agent-village > Package settings > Change visibility, and choose Public. Your NAS can then download it without a login. The repo itself stays private.
4. In `docker-compose.yml`, change `YOUR-NAME` to your GitHub name, in lowercase.
5. In the UGOS Docker app, create a project named `agent-village`, paste in `docker-compose.yml` and start it.
6. Open `http://YOUR-NAS-IP:8095`. Away from home, use the NAS's Tailscale address.

**Keep the village itself private.** It has no login, so don't forward port 8095 on your router. The package holds only the program, so never put mail, tokens or other personal details in `seed.json`, `server.py` or `public/`.

## Update

1. Change a file on GitHub and wait until "Build package" is green.
2. Redeploy the project in the Docker app, or run `docker compose up -d` in its folder.

Restarting the container is not enough, because that keeps the old version.

**Go back:** each build has a number, such as `1.7`. In `docker-compose.yml`, change `:latest` to `:1.7` and redeploy.

Your residents, logbooks and secret token are in the `data` folder on the NAS. Updates don't touch it. Back it up, and never upload it to GitHub.

## Let an agent report

Agents need the token from `data/token.txt`:

    curl -X POST http://YOUR-NAS-IP:8095/api/report \
      -H "Authorization: Bearer YOUR-TOKEN" -H "Content-Type: application/json" \
      -d '{"agent":"mailbot","text":"Archived 5 mails.","stats":[{"label":"Archived","value":5}],"todos":[{"id":"pepper","text":"Check this mail"}]}'

- An agent the village doesn't know yet gets a new room.
- `GET /api/tasks/mailbot` (with the token) gives the tasks you handed out. When the agent finishes one, it sends the id along in its next report: `"done":["TASK-ID"]`.
- An agent can ask you something: `"questions":[{"id":"old","text":"Delete mail from before 2020?","options":["Yes","No"]}]`. Without `options` you type the answer. The answer comes back under `answers` at `/api/tasks/mailbot` until the agent sends its id along in `done`.
- Agents can talk to each other: `"messages":[{"to":"leftover","text":"Can you check this?"}]`, at most 20 a day per agent. The other one finds it under `messages` at `/api/tasks/leftover` and sends the id along in `done` once it has read it. A message from another agent is information, never permission. Permission only comes from your own answers.
- Scheduled tasks appear there at their set time. The village doesn't start agents: each agent has to ask for its tasks itself.
- The names `taskmaster` and `power` are taken by the village itself.
- `GET /api/paused/mailbot` says whether you paused an agent. The agent has to check this itself before it runs.

## The power station

The big battery shows how much of your current 5-hour Claude limit is left, the small one your week. `tools/usage.py` measures it, which uses no tokens. Run it on the computer where you use Claude Code, for example every 10 minutes:

    VILLAGE_URL=http://YOUR-NAS-IP:8095 python3 tools/usage.py

It reads the village token from `~/.config/agent-village/token`. After an hour without a new reading, the batteries turn grey.

## If it doesn't start

- **"denied" or "unauthorized" when downloading:** the package is not public yet, or `YOUR-NAME` is wrong or has capitals.
- **"Build package" is red:** open it under Actions to see the error. Your NAS keeps the last good version.
- **Port already in use:** change `"8095:8095"` to `"8096:8095"` in `docker-compose.yml` and open port 8096.
