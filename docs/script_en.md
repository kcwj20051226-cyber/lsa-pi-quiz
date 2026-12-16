# "Pi-opoly" 10-Minute Final Presentation Script (English Edition)

- **Target Deck**: `LSA-Final-v2_2.pptx` (11 slides — projected in Chinese; this script is 100% aligned paragraph-by-paragraph with `docs/script_zh.md`)
- **Estimated Total Time**: **9 minutes 50 seconds** (~6 min 20 sec talk + ~3 min 30 sec Live Demo)
- **Speaker Handoff**: **Speaker A** presents P1–P5 and hands off at the end of P5 to **Speaker B** for P6–P11 and the Live Demo.

---

## Pacing & Time Allocation

| Slide | Slide Title (Projected / English) | Est. Time | Elapsed | Speaker |
|---|---|---|---|---|
| **P1** | Pi-opoly (Cover) | 25s | 00:00 – 00:25 | Speaker A |
| **P2** | Join via Phone — Zero Internet Needed | 45s | 00:25 – 01:10 | Speaker A |
| **P3** | Two Game Modes | 45s | 01:10 – 01:55 | Speaker A |
| **P4** | How a Player Request Flows | 45s | 01:55 – 02:40 | Speaker A |
| **P5** | Rush Monopoly Mode (Turn Flow) | 45s | 02:40 – 03:25 | Speaker A -> Handoff |
| **P6** | Manage Questions Easily with Excel | 35s | 03:25 – 04:00 | Speaker B |
| **P7** | Offline Audio & Voice | 40s | 04:00 – 04:40 | Speaker B |
| **P8** | LSA System Administration & Pi 3B Verification | 70s | 04:40 – 05:50 | Speaker B |
| **P9** | DEMO (Live Play + Fault Injection) | 210s (3.5 min) | 05:50 – 09:20 | Speaker B / Team |
| **P10 – P11** | Job Assignment + Thank You | 30s | 09:20 – 09:50 | Speaker B / Team |

---

## Slide-by-Slide Spoken Script

### P1 | Pi-opoly — Cover (Est. 25s)
- `[Stage Cue]`: Smile at the audience, gesture naturally toward the Raspberry Pi 3B and 3.5 mm speaker on the podium, then advance to P2.

> Hello professor, TAs, and everyone! We are Group 8, and today we are presenting our final project — **Pi-opoly**, an offline multiplayer quiz and board game on Raspberry Pi.
>
> As you can see on the desk, this tiny Raspberry Pi has no internet cable plugged in at all, yet everyone in this room can join and play right from their phones. Let us walk you through how it works, and then we will invite you all to play live!

---

### P2 | Join via Phone — Zero Internet Needed (Est. 45s)
- `[Stage Cue]`: Switch to P2. Point toward `192.168.4.1` on the left card when mentioning the static IP, then advance to P3.

> Many of us have played Kahoot in class or at club events. But whenever the classroom is in a basement, has no Wi-Fi, or too many people connect at once, cloud games freeze immediately.
>
> So we turned this Raspberry Pi 3B — with just 1 GB of RAM — into **both a Wi-Fi hotspot and the game server**. We use `hostapd` to broadcast our own Wi-Fi network and `dnsmasq` to hand out IPs automatically, with the Pi fixed at `192.168.4.1`.
>
> Players do not need any app or account. Just connect to the hotspot, scan the QR Code to open `/play`, type a nickname, and you are in. Besides downloading packages during initial setup, the entire game runs 100% offline.

---

### P3 | Two Game Modes (Est. 45s)
- `[Stage Cue]`: Switch to P3. Gesture to the shared lobby banner at the top, then left (Classic Quiz) and right (Rush Monopoly), then advance to P4.

> To fit both quick classroom reviews and fun party events, we built two game modes inside one shared lobby. The host picks the mode at the start, and every player's phone UI switches automatically — no need to change URLs.
>
> On the left is **Classic Quiz Mode**: four color buttons with a countdown timer. Correct answers earn 100 base points plus up to 50 speed bonus points. Answer streaks trigger a Combo effect, and each round reveals the explanation and live rankings.
>
> On the right is our signature **Rush Monopoly Mode**: hosts can pick a fast 15-tile track or a standard 30-tile track. Players take turns rolling dice, answering questions, and drawing fate or chance cards, so anyone falling behind still has a real shot at a comeback.

---

### P4 | How a Player Request Flows (Est. 45s)
- `[Stage Cue]`: Switch to P4. Trace the flow from left to right (`Phone -> Nginx -> Gunicorn -> Flask -> SQLite`), then advance to P5.

> Next, let's look at what happens behind the scenes when you tap a button on your phone.
>
> Your phone browser sends the request to **Nginx on Port 80**, which acts as our reverse proxy. It handles incoming traffic cleanly and forwards dynamic requests to our local **Gunicorn** server.
>
> Inside, our **Flask API** runs all core game logic — scoring, dice rolls, card draws, and the question admin panel. Every move and score is saved immediately to a local **SQLite** database, pre-loaded with 50 built-in Linux command questions so it is ready to play right after boot.

---

### P5 | Rush Monopoly Mode — Turn Flow (Est. 45s)
- `[Stage Cue]`: Switch to P5. Walk through steps `01` to `04` from left to right, then look toward **Speaker B** for a clean handoff.

> When building Rush Monopoly, we separated **game logic** from **card data**: `app/race.py` handles turn rules, while all 20 Linux-themed fate and chance cards live in `data/cards.json`. That way, we can edit card jokes anytime without touching Python code.
>
> Each turn follows four clear steps: Step 1, `ROLL` — the active player rolls on their phone. Step 2, `MOVE` — the big screen animates the piece hopping tile by tile. Step 3, `TILE` — wrong answers on quiz tiles trigger a Chance card, while Fate tiles draw a Fate card. Step 4, `CARD` — effects like swapping places or rolling again take effect, and the host also has a "Skip Turn" button in case someone's phone goes to sleep.
>
> Now I will hand it over to my teammate to cover our Excel question admin, offline voice commentary, and our core LSA system administration results!

---

### P6 | Manage Questions Easily with Excel (Est. 35s)
- `[Stage Cue]`: Speaker B steps in, switches to P6, speaks warmly through the four cards, then advances to P7.

> Thank you! Next, I will cover our question admin panel, offline audio, and Linux system administration.
>
> Editing raw JSON files every time a teacher wants new questions is not practical. So we built a password-protected web panel at `/host/questions`, where hosts can log in to browse, add, edit, or delete questions directly in the browser.
>
> Even better, it supports bulk Excel CSV imports. You can download a template that works smoothly with both `UTF-8 (BOM)` and `Big5` encodings — no garbled characters. Hosts can choose to append new questions or replace the entire bank, covering categories, prompts, four options, answers, and explanations in one click.

---

### P7 | Offline Audio & Voice (Est. 40s)
- `[Stage Cue]`: Switch to P7. Gesture toward the 3.5 mm speaker on the desk, and slow down slightly on the final clarification sentence before advancing to P8.

> To bring real game-show energy to the room, we plugged a physical speaker straight into the Pi's 3.5 mm audio jack, using `espeak-ng` and `aplay` for 100% local sound and voice output.
>
> We added two thoughtful details here. First is **Anti-Spoiler SFX**: in Classic Quiz mode, submitting an answer only plays a neutral `lock.wav` sound. We wait until the reveal screen to play right or wrong audio, so fast players never spoil the answer for everyone else.
>
> Second, all sound effects and offline Chinese voice commentary run through a **background audio queue**, so playing sound never blocks our web API. Just to clarify: this is a **one-way event broadcast**, not microphone voice recognition.

---

### P8 | LSA System Administration & Pi 3B Verification (Est. 70s | Key Grading Slide)
- `[Stage Cue]`: Switch to P8. This is the core LSA grading slide — speak clearly and pause briefly on each key number before advancing to P9.

> This slide highlights how we applied this semester's LSA concepts directly on the Raspberry Pi, across three main areas.
>
> First, **User Permissions and Service Governance**: we never run our web app as root. Instead, it runs under a dedicated least-privilege user called `quizapp`, managed by `systemd`. Because the Pi 3B only has 1 GB of RAM, we set `MemoryMax=300M` to protect the system, along with `Restart=on-failure`, so if the server crashes, it automatically recovers in just 2 to 3 seconds.
>
> Second, **Firewall Security and Automated Hot Backup**: our `ufw` firewall denies all incoming traffic by default and only opens four required ports — SSH 22, DNS 53, DHCP 67, and HTTP 80. Meanwhile, a `systemd timer` runs an online SQLite hot backup every 15 minutes without locking live gameplay, automatically rotating and keeping the latest 14 snapshots.
>
> Third, our **Pi 3B Real-Device Stress Test**: with 5 phones and 1 host laptop playing live together, total memory usage was only **392 Mi out of 905 Mi**, leaving **512 Mi free** and **0 B of Swap** — completely smooth with zero lag. Even after pulling the power plug, it cold-boots and becomes ready to play in **under 60 seconds** with zero manual commands!

---

### P9 | DEMO — Live Play & Fault Injection (Est. 3 min 30s)
- `[Stage Cue]`:
  1. Stay on P9 for ~20s so the audience can connect.
  2. Press `Alt + Tab` to switch to browser `http://192.168.4.1/host`, show the QR Code, and run 2–3 turns of the 15-tile Rush Monopoly (Easy bank) (~2 min).
  3. Keep the live game visible alongside the SSH terminal, run `sudo kill -9 $(pgrep -f gunicorn | head -n 1)` (~1 min) to show 2–3s auto-recovery with zero score/board loss, then return to P10.

> Now for the most exciting part — our live demo! We invite the professor, TAs, and classmates to pull out your phones and connect to Wi-Fi **`LSA-Quiz-Arena`**, password **`lsa2026quiz`**.
>
> Once connected, if your phone pops up a "No Internet Connection" warning, please tap **"Keep Connected"**. Then open your browser to **`http://192.168.4.1/play`**, or simply scan the big QR Code I am about to switch to.
>
> `[Switch to browser /host and start game]`
> Great, we see players joining the lobby! Let's start a 15-tile Rush Monopoly game with the Easy question bank — listen closely to the 3.5 mm speaker on the desk! ... First player, tap Roll on your phone; watch the piece hop tile by tile on the big screen. If someone misses a question, they draw a Chance card, and the host clicks Confirm to trigger the effect.
>
> `[Show SSH terminal side-by-side with the live game, ready for kill -9]`
> While everyone's pieces are right in the middle of the board, let's run our signature LSA **live fault injection test**! Watch the Pi terminal on the right — I am going to run `sudo kill -9` to forcefully kill the Gunicorn backend process right now!
>
> `[Press Enter]`
> Look at the web page on the left: it briefly shows an offline warning... one second, two seconds — and it is back! `systemd` automatically revived the service in 2 to 3 seconds, and every player's score and board position is 100% intact. We can keep rolling right where we left off!

---

### P10 Job Assignment + P11 Thank You (Est. 30s)
- `[Stage Cue]`: Return to P10 for ~15s to briefly acknowledge team roles, then advance to P11 and bow/thank the audience.

> `[P10]`
> Finally, here is our Group 8 job assignment: 陳昱維 handled LSA system deployment, full-stack and audio development; 陳少宇 designed the slides; 卓進幸 and 陳傳盛 led the presentation; and the whole team collaborated on ideation and gameplay testing.
>
> `[Switch to P11]`
> That concludes our presentation on **Pi-opoly**. Thank you professor, TAs, and everyone for listening and playing along — we welcome any questions!

---

## Appendix: Live Q&A Cheat Sheet (5 High-Probability Questions)

### Q1: Why not use the internet or a better-sounding cloud TTS like Google TTS?
> Our core goal is a 100% plug-and-play offline system, because cloud services break whenever classroom Wi-Fi drops or there is no internet. Local `espeak-ng` sounds slightly robotic, but it is ultra-lightweight, has zero network latency, and runs effortlessly on a 1 GB RAM Pi 3B.

### Q2: Will the 15-minute SQLite backup lock the database during a live match?
> No. Our SQLite database runs in WAL (Write-Ahead Logging) mode, and our backup script uses SQLite's built-in `.backup` online hot-backup command instead of a raw `cp`. It safely copies a consistent snapshot in the background without blocking active players.

### Q3: How many players can join at the same time on a Raspberry Pi 3B?
> Based on our stress test, 5 live players still leave `512 Mi` of free RAM, so the software stack itself can easily handle 20 to 30 players. The real limit is the Pi 3B's built-in 2.4 GHz Wi-Fi chip, which is most stable around **10 to 15 devices**; for a big classroom of 30 to 50 people, we can simply plug the Pi into any standard Wi-Fi router via Ethernet and stay 100% offline.

### Q4: Why didn't scores or board positions disappear after running `kill -9`?
> Because we do not keep game state inside Python's temporary RAM. Every turn's score, tile position, and card state is written directly to SQLite on disk, so when `systemd` restarts the process 2 seconds later, the browser reconnects and resumes seamlessly.

### Q5: What if a student connects to `LSA-Quiz-Arena` but their browser cannot open the page?
> There are two common causes. First, the phone may have auto-switched back to 4G/5G after noticing no internet — tapping "Keep Connected" or toggling mobile data off fixes it immediately. Second, some browsers auto-upgrade to `https://`, so making sure the address starts with **`http://192.168.4.1/play`** resolves it right away.
