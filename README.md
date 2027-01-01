# Breakfast

<img src="media/logo.webp" alt="The Breakfast logo: a fried egg with a dartboard on it and a dart in the yolk" width="180">

Breakfast is a self-hosted scoring system for your steel-tip dartboard. It detects the darts with three USB cameras, shows a
live scoreboard on any screen in the room, announces the game with a built-in voice caller, offers X01, more game modes and
practice drills, keeps lifetime statistics and can drive LED displays over MQTT.

<img src="media/tv-x01.webp" alt="An X01 leg on the TV view: the remaining score, the suggested checkout, the darts of the turn and the dartboard" width="720">

## Features

- [Dart detection](#dart-detection): three USB cameras around the board, set up in the browser
- [Live scoreboard and TV view](#tv-view): full screen on a TV or tablet, with checkout suggestions and a live dartboard
- [Games and drills](#games-and-drills): X01 with tournaments, Elimination, Target Battle, Killer, Cricket, Field Training, a Warm-up, Black Belt and a Checkout Trainer
- [Voice caller](#voice-caller-and-voice-packs): announces the game, with English and German voice packs or your own from Breakfast Cloud
- [Statistics](#statistics): averages, records, heatmaps and leaderboards
- [Achievements](#achievements): badges for milestones such as a 180 or a nine-dart leg
- [Scenes](#scenes): sounds and effects at special moments of a game, drawn as a flow
- [Online play](#online-play): play one Elimination or X01 match together with players at other locations
- [Circle of friends](#circle-of-friends): installations of a group of friends share their matches and talk in voice chat channels, so a player has his statistics and achievements wherever he plays
- [Usage reports](#usage-reports): optional anonymous usage and error reports, off by default
- [Stream Deck](#stream-deck): keys of an Elgato Stream Deck or an Ulanzi D200H that reset the board and show its status, optional
- [MQTT output](#mqtt) for LED strips and Home Assistant, optional
- [Installation](#installation) on Windows, with Docker or from source, with [self-update](#updates)
- [Settings](#web-ui) in the browser, English or German interface

## How it works

```
  three USB cameras ── Breakfast
                      │
          ┌───────────┼───────────────┐
       Web UI        MQTT          Voice caller
   (phone, tablet,  (LED strips,   (announcements play in a
     TV, PC)         Home Assistant) browser on /audio, on the
                                     device with the speakers)
```

## Installation

### Windows

Download `breakfast-windows-vX.Y.Z.zip` from the latest release. It contains a single folder with
`breakfast.exe`; Python and Docker are not needed.

1. Unzip it, for example to `C:\Breakfast`, and start `breakfast.exe`. Your browser opens the Settings page:
   choose the three cameras under **Board Cameras** and save, then set up the board on the **Board** page (see
   [Dart detection](#dart-detection)).
2. Windows asks once whether Breakfast may use the network. Allow it for private networks so that a TV or
   phone can reach `http://<pc>:8080`.
3. Optional: run `install-autostart.ps1` with PowerShell to start Breakfast when you log in
   (`remove-autostart.ps1` undoes it).

Everything Breakfast stores lives in the `data` folder next to `breakfast.exe`; back it up to keep your
statistics. The program is not signed: if Windows says "Windows protected your PC", choose **More info**,
then **Run anyway**. Microsoft Defender may also put `breakfast.exe` into quarantine, which happens to many unsigned
programs packed with PyInstaller. Restore it under Windows Security → Virus & threat protection → Protection history
(**Actions** → **Allow on device**), or add the Breakfast folder as an exclusion before you unzip it.

### Docker

```bash
git clone https://github.com/3lefeint/breakfast26.git
cd breakfast26
mkdir -p data/sessions data/sounds
cp config.toml.example data/config.toml   # fill in your values
tools/detection_host/install.sh "$PWD"    # Linux: hands the cameras of the host to the container
docker compose up -d
```

The script writes a udev rule and a `docker-compose.override.yml`, see [its README](tools/detection_host/README.md).

**Run as a normal user.** By default both containers run as root, so the files they create in the checkout and in `data/`
belong to root. To run them as your own user, put your ids into the untracked `.env` next to `docker-compose.yml`:

```bash
printf 'BREAKFAST_UID=%s\nBREAKFAST_GID=%s\nBREAKFAST_DOCKER_GID=%s\n' "$(id -u)" "$(id -g)" "$(stat -c %g /var/run/docker.sock)" >> .env
```

An installation that has run as root first hands the checkout over once, otherwise the updater cannot change the files root
created and rolls the update back: `docker compose down`, then
`docker run --rm -v "$PWD":/w alpine chown -R "$(id -u):$(id -g)" /w`, then `docker compose up -d`.
Without these variables nothing changes. Windows (Docker Desktop) does not need this.

### From source

Needs Python 3.11+ and Node.js 22+.

```bash
git clone https://github.com/3lefeint/breakfast26.git
cd breakfast26
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
(cd frontend && npm ci && npm run build)
cp config.toml.example config.toml   # fill in your values
python main.py
```

To run it as a service on Linux, copy `systemd/breakfast.service` to `/etc/systemd/system/`, replace
`YOUR_USER` and the paths in it, and run `sudo systemctl enable --now breakfast`.

Then open `http://<host>:8080`.

## Configuration

Breakfast reads `config.toml` (from the project folder, or from `data/` for Docker and Windows). Every option
is documented in `config.toml.example` and can be changed in the browser under **Settings**. The minimum is:

```toml
mode = "direct"

[web]
port = 8080
```

The other sections (`[cameras]`, `[audio]`, `[mqtt]`, `[stats]`, `[online]`, `[telemetry]`, `[updates]`, `[logging]` and more) are described in
`config.toml.example`. MQTT and statistics can be switched off (`[mqtt] enabled = false`, `[stats] db = "none"`).

With Docker the port is the one the host publishes, `BREAKFAST_PORT` in an untracked `.env` file next to
`docker-compose.yml` (default 8080); Settings → Dev sets it, checks that it is free and recreates the container.

## Using Breakfast

### Web UI

Open `http://<host>:8080` from any device on your network. **Play** sets up and starts the games and drills,
**Players** lists the players with their profiles and achievements and merges a player that was created twice (for example after a name change) into another one or deletes a player, **Stats** shows the statistics, and
**Settings** edits everything in `config.toml` without touching the file, in tabs: **Board Cameras**, **Connections** (Breakfast Cloud,
MQTT, usage reports), **Appearance** (language, palette with its accent color, animated background), **Audio & Voice** (caller, voice pack,
achievement sounds), **Stream Deck** and **System** (updates, statistics).
It stays available while a game runs, with a link back to the game. A setting that needs a restart is listed in a
notice with a Restart button. The TV view (`/#tv`) and the `/audio` page are described below.

<table>
<tr>
<td width="50%"><img src="media/play.webp" alt="The Play page with the games and drills"></td>
<td width="50%"><img src="media/settings.webp" alt="Settings, here the look of the interface"></td>
</tr>
</table>

### Dart detection

Breakfast reads the darts from three USB cameras around the board. Choose which camera is which under Settings → **Board
Cameras**, with the picture size of each; no other program may use them at the same time. Breakfast tells the cameras apart by
their USB port, so plug each one back into the same port. The **Board** page then sets up a new board (empty the board, let it
be found, click on the 20 in each picture), shows what the cameras see and has the calibration, the fine adjustment and the
reset of the board.

Pictures are not saved unless you switch on *Save pictures* in the settings of the Board page. They help to improve the detection
and show the area in front of the board, including hands and arms. *Recordings* on the same page exports chosen sessions as a zip;
nothing is uploaded.

### TV view

Press **Open TV** in the top bar (or open `http://<host>:8080/#tv`) on a display near the board. Starting a game opens it by itself. It shows whichever game is running. For X01 that
is the scoreboard with the remaining score, the suggested checkout (with a "Bogey" badge for scores that
cannot be checked out), the round and the darts thrown in the leg, and the live average, 180s and checkout rate next to each player. A
dartboard shows where each dart of the current turn landed.

The X01 view also controls the board: undo the last detected throw, skip to the next player and
reset the board. To correct a misread dart, or to enter one the board did not see, tap its box and press the spot on the
dartboard (a magnifier shows it); the dart is stored where you let go.

### Games and drills

- **X01**: with scoreboard, checkout suggestions and voice calls. Choose the base score, double or master in and
  out, the legs to win and any number of players; a bull-off or a draw decides who starts, and the first thrower moves
  one place on with every leg, also in a rematch; the TV marks the player who threw first in the leg with a bar at the
  left of their row, and the match shows its rules (base score, in and out, legs to win) above the
  player list. With a max rounds limit (15, 25 or 50, off by default) a leg that nobody has checked out
  after that many rounds is decided by a bull-off, the closest dart wins; such a leg counts as a win but stays out of
  the best-leg statistics. The match is stored like any other X01 match, and undo, the Next button and corrections
  of a dart work as in Elimination.
  A summary of the match (averages, the remaining score per turn, the darts on the board and every turn with the
  fields hit) opens from the result on the TV view and from the match list of the X01 statistics; it can be saved as an image.
- **X01 tournament**: single elimination in the X01 mode of Breakfast, optionally after a group stage. Pick the players (a new one can be added on the
  spot), the base score, the in and out mode, the max rounds, a bull-off or a draw for who throws first, and the legs to win per round,
  so the final can be longer than the first round. A tournament can be played for prize money: a pot, a currency (free text,
  CHF by default) and the split in percent over the winner only, 1st and 2nd, or 1st to 3rd (amounts in whole units, the
  rounding rest goes to 1st). With three paying places the losers of the semi-finals play a third-place match over the legs of the semi-finals, which needs at
  least four players; after a walkover in a semi-final the loser of the other semi-final takes 3rd without a match. The bracket shows what the final and the third-place match are worth. The bracket is drawn at random as soon as there are two players, byes
  included (it is rounded up to the next power of two, a bye moves on without a match), and any two seats can be swapped
  by hand. A new tournament shows its bracket or groups first and waits until the first match is started, the next one of the
  draw or any other; the bracket waits in the same way after a group stage. Before every match the players can throw a few
  practice darts that do not count, until *Start match* is pressed (this can be switched off). After a match the TV view shows the winner in a
  large overlay and moves the winner into the next round of the bracket (the scene trigger
  *Player advances* can add a sound). Then its result waits half a minute, then the
  next pairing starts by itself (this can be switched off); the TV view shows the whole bracket between the matches. Any open
  pairing can be clicked in the bracket to start it next, or to mark an absent player: the other one moves on without a match
  (a walkover, marked in the bracket, which can be taken back until that player's next match starts). Between matches a
  tournament can be paused, for example to go on another day: the board is then free for every other game, and the
  tournament waits with its bracket on the Tournament page of the Home app until it is resumed. Several tournaments can be paused
  at once. The tournament is stored, so it survives a restart (a match in play is offered again, see [Updates](#updates)),
  and its matches count in the statistics like any X01 match; a walkover counts in none. After the final the Home page
  shows a summary of the tournament (on the TV a button switches from the bracket to it; a finished tournament in the list
  of tournaments played opens it too): the places with their prize money, per player the matches won, the
  average, the highest turn and checkout, the 180s and the best leg, the best of each kind, and the walkovers. The summary
  and the bracket can each be saved as an image.
  With the format *Groups + knockout* the players are first drawn into groups (choose how many, 3 to 6 players each; two
  players can be swapped by hand). Everyone plays everyone in their group, over the legs set for the group stage, and the
  best 1 or 2 of each group move on into the bracket. The table of a group ranks by wins, then leg difference, then the
  matches among the players who are level, then the average; players still level play one deciding leg, all of them
  together, when it decides who moves on or who is 1st and 2nd. A walkover counts as a win by the legs to win to nil.
  Until the group stage is over the bracket shows the group places ("1st group A"): group winners get the byes, and with
  two moving on the places cross over (1st A against 2nd B, 1st B against 2nd A), so players of the same group meet as
  late as possible. The scene trigger *Player advances* fires once for a player as soon as they are sure to move on out
  of the group. The summary and the bracket picture show the final group tables.
- **Elimination**: any number of players, each with a number of lives. Every turn has to beat the total of
  the previous turn, otherwise the player loses a life; the last player with lives left wins. Turns can be
  corrected and undone, and a dart the board did not detect can be entered by hand and the Next button ends a turn without pulling the darts. An optional hint on the TV view marks the fields on the board that still beat the
  target.
- **Target Battle**: in each round, all players throw at the same target number, and only a dart on that
  number scores. A wheel picks a random target every round, or you set the order yourself. Single, double and
  triple score 1, 2 and 3 points, or you practice with only one of them counting.
- **Killer**: every player gets a number. Hitting the double of your own number makes you a killer, and a
  killer takes a life from an opponent by hitting the double of that opponent's number. The last player left
  wins. The setup picks the order (bull-off or random), the numbers (thrown with the weak hand or random) and
  whether singles on your own number make a killer too (two in one round or three across rounds). Special
  rules: singles take lives, own goals, and a triple on another player's number either swaps that player's
  killer status or gives them a life.
- **Cricket**: close 15 to 20 and the bull with three marks each and score on the numbers the others still have
  open. Variants: Standard, Cut-Throat (the points go to the opponents, the fewest win), No Score (first to close
  wins) and Tactics (10 to 20 and the bull). For 1 to 8 players or teams of equal size, over legs, with a bull-off
  or in the order of the list, and with an optional limit of rounds after which the best score wins the leg. The TV
  view shows the classic marks (`/`, `X`, circle) in a column per player or team.
- **Computer opponent**: Elimination, Killer, Cricket, X01 and X01 tournaments can be played against the computer, so one
  person can play a full match on the board. It plays at one of five stages from beginner to pro (about 90 % of a
  beginner's darts land on the board, all of a pro's, and the pro hits the triple 20 about every third dart).
  It throws its three darts with short pauses, and the TV view, voice calls, undo and corrections work as for a
  player. After an undo or a correction while it is up, it waits until *Next player* or *Continue bot* lets it
  play on. In X01 it aims at the triple 20 until it can finish, then follows the checkout chart for the chosen out
  mode. In Elimination it aims at the field that gives it the best chance to beat the total when that chance is
  clearly higher than at the triple or single 20. In Killer it throws anywhere on the board for its number; as a
  killer it goes for the other killers first, then for the player with the most lives. In Cricket it closes its
  highest open number and scores where an opponent is still open when it is behind (in Cut-Throat it piles points on
  the leader); the two lowest stages also pick a poor target now and then. No computer players in teams. The match is stored, but
  the computer has no stats, leaderboard entries or achievements.
- **Field Training**: one player throws a fixed number of darts at a single field, a number or the bull. The
  result shows the points, the hit rate and a rating.
- **Warm-up**: a round over every segment of the board for one player. Throw at each field until it is hit: the
  big singles from 1 to 20, the bull, the small singles from 1 to 20, the bull, the doubles from 1 to 20, the
  bull, the triples from 1 to 20 and the bull's eye. Switch on only the stations you want, for example the big
  singles and the triples, or leave them all; the order stays, the bull comes between the stations. There is no limit of darts per field, and after a hit the next field
  is up, also for the darts left in the turn. The board lights the part of the field that is up, the result
  shows the darts per station and the fields that took the most, and compares the run with your earlier ones
  over the same stations.
- **Black Belt**: a doubles drill for one player. Hit D1 to D20 and finally the bull's eye, in order (or from
  D20 down to D1). If a field is not hit with its darts, you start again from the beginning. You earn the
  belt by getting through the whole ladder in one go.
- **Checkout Trainer**: three exercises for finishing. *Random checkout* draws a score you can finish with
  three darts, and you throw it on the board (the standard route can be shown while you throw). The Stats page
  shows which scores work and which do not. *Route quiz* and *Setup shots* are played on a virtual board
  without darts, also on a phone: tap the first dart of a route, or tap the darts that set up a finish and see
  what is left and what that rest allows.

<table>
<tr>
<td width="33%"><img src="media/tv-elimination.webp" alt="Elimination on the TV view"><br><sub>Elimination</sub></td>
<td width="33%"><img src="media/tv-target-battle.webp" alt="Target Battle on the TV view"><br><sub>Target Battle</sub></td>
<td width="33%"><img src="media/tv-killer.webp" alt="Killer on the TV view"><br><sub>Killer</sub></td>
</tr>
<tr>
<td width="33%"><img src="media/tv-field-training.webp" alt="The result of a Field Training run"><br><sub>Field Training</sub></td>
<td width="33%"><img src="media/tv-black-belt.webp" alt="The result of a Black Belt run"><br><sub>Black Belt</sub></td>
<td width="33%"><img src="media/tv-warm-up.webp" alt="The Warm-up on the TV view"><br><sub>Warm-up</sub></td>
</tr>
</table>

### Voice caller and voice packs

With `[audio] dir` set, Breakfast announces X01 matches itself: the start and end of legs and matches, every
dart, turn totals, checkouts ("you require ...") and busts. The sound plays in a browser tab on `/audio`.
Open it on the device that is connected to the speakers, click **Enable sound** once and leave the tab
open.

A voice pack is a folder of plain `key.mp3` files. Two ready-made packs, English (`tools/voicepack_ryan.toml`)
and German (`tools/voicepack_leni.toml`), can be generated from text with `edge-tts` and `ffmpeg`:

```bash
pip install edge-tts
python tools/generate_voicepack.py tools/voicepack_ryan.toml --out <audio dir>/profiles/ryan
# then set [audio] profile = "ryan"; your own files stay as fallback
```

Choose the pack under **Settings → Audio & Voice → Caller**; a standard pack makes its files by itself and fills in missing ones
every 10 minutes (`[audio] auto_generate_minutes`, `0` switches it off). The choice counts at once, without a restart.

**Voice packs of your own** are made in the portal of Breakfast Cloud (see *Breakfast Cloud* below): change the texts, record
your voice, let a computer voice speak, import the files of an existing pack, and share a pack with a circle. An installation
that is paired with your account offers these packs beside the standard ones, loads the one you choose, keeps it up to date and
plays it without the internet.

The **names of players** come from their accounts at Breakfast Cloud, spoken in the voice of the pack. A player can also get one
or more sounds of the sound library as his name call (**Players → Name sounds**, picked from the library or recorded in the
browser); one of all is played at random. For a player without either the pack says `unknown_player`.

[VOICE_PACKS.md](VOICE_PACKS.md) lists every call key.

### Statistics

Every turn is stored locally in `stats.db`. The **Stats** page has a view for each game mode with records,
comparisons between players and recent matches; for X01 also per-player details such as a score histogram
and a heatmap of the board. Leaderboards rank players by average, 180s and checkout rate.
A game that is cancelled before its end is not stored, and a match can be deleted from the list of recent matches
(it asks for the location PIN when one is set).

<img src="media/stats-x01.webp" alt="The Stats page for X01" width="600">

### Achievements

Players earn achievements in their matches: a bullseye, a 180, a big checkout, streaks, a nine-dart leg and
many more, some with several tiers and some secret. They appear as badges in the player profile. Only
matches played after achievements were first enabled on your installation count. Most are announced as soon
as they happen (a bullseye with the dart, a 180 with the third dart, before the darts are pulled) and made final when the match ends, so a game with many players does not end with a long run
of banners.

<img src="media/player-profile.webp" alt="A player profile with its achievements" width="600">

When a match ends, the TV announces what was earned, and the result page of the match lists it (also in the details of the
match in the Stats page):

<img src="media/achievement-banner.webp" alt="The achievement banner on the TV view" width="420">

### Scenes

A scene says what happens at a special moment of a game: a 180, a bust, a lost life, the start of a player's turn. It is drawn
as a flow in **Settings → Audio & Voice → Scenes**. A *trigger* names the moment (X01, Elimination or Cricket), *conditions* let the flow
go on or stop it (a score from 140 on, a chance of 1 in 10, one player), *actions* play a call of the voice pack or a sound of the
sound library, show confetti, a flash or a banner on the TV view, or wait. Select a node and add the next one to connect them,
or drag from the dot below a node to another node. The flows run from top to bottom. A condition leads on at **yes** or **no** (if / else, and an else-if is another condition on *no*). *Switch* takes one output by a value (a player) or a band (a score up to 10, up to 15, ...), *Combine* holds 2 to 6 checks (a fact compared with a number, a chance, players, an achievement) and answers yes when all, any or none of them hold, *Random* takes one of the next steps by chance (a connection can have a weight), a *sound* step can hold several sounds with a weight each and plays one of them every time (a short text can be turned into a sound there with one of the voices of the voice packs), *Once* lets the flow through the first time per match or leg, also per player, *Achievement* asks whether the player of the moment has earned an achievement before (from a tier on), and the **Fun mode** switch (Settings → Audio & Voice → Caller) is a fact every scene can ask for, so a sound can play only in the fun mode (`fun = true` under `[caller]` in `config.toml`). Upload or record sounds in the **Sounds** tab (the microphone needs a page opened over `https` or on `localhost`): the editor cuts the part you pick, sets a fade in and out (handles on the waveform, the white one for the length, the colored one for the curve) and brings every sound to the same loudness (needs `ffmpeg`, which the Docker image and the Windows build include); *Auto trim* proposes the cut and short fades, and three optional effects (low cut, noise reduction, compressor, all off) can be tried with *Listen with effects* before saving; the waveform zooms with Ctrl + wheel, a click plays, the space bar starts and stops;
A scene can also start when a player of a tournament advances (with the round and whether it was the final), or when a player earns an achievement (with its id, tier, difficulty and whether it is secret), for a sound of your own instead of the standard one. Of your own scenes only one plays a voice at a moment: the first in the list (move them with the arrows) that plays a sound or a call on the voice channel; the voice steps of the later ones are skipped, ambient sounds and effects are not. The "i" next to a scene's name tells which earlier scene can take the voice before it.
**Test** plays a scene once with sample values, sound and effects, and names a step that could not run. A scene works as soon as it is saved.

The editor can fill the whole window (the corner icon next to **Fit**), zooms with Ctrl + wheel, moves its view when you drag the background, selects several nodes with Shift and a frame, removes a connection or a node with a double or middle click, and undoes with Ctrl+Z and Ctrl+Y.

The calls a game makes by itself are the **standard scenes** of the page, listed under the title of their game: for X01 the start
of a match and of a leg, the turn start with the checkout call, the turn total with the ambient sound, a bust, a won leg and match
(only the call of each dart stays in the program); for Elimination the start, the score, a lost life, `close` and the winner.
Open one to see what the game does at that moment, change it, and **Back to the original** takes your change away. A sound
of a scene of your own that is set to replace the call keeps the standard scenes of its moment from running.

Scenes can also be made through the REST API of Breakfast. [SCENES.md](SCENES.md) is the technical reference for it: every node with its fields and limits, the triggers with their facts, the routes, and examples. The interactive API description is at `/docs` (Swagger UI) and `/openapi.json` of a running Breakfast.

### Online play

Play one Elimination or X01 match together with players at other locations, each on their own Breakfast
installation: from the *Online* tab of the Elimination page or of the X01 page. One site hosts the match; the others join
with its join code and a shared password, or, if the sites are linked, with one click. Each site adds its own players, the
host sets the rules and the order, or leaves *Random order* on, which draws the order when the match starts, and starts the
match. Every site stores the whole match, the players of the other sites as guests (`name@site`): they appear in the match
but have no entry in the Players tab, no ranking and no achievements here. A guest the circle admin mapped to a local player
counts as that player, also for matches stored before. Online play needs a board that is connected (see *Breakfast Cloud*
below) or a relay of your own (a small Cloudflare Worker, see [relay/README.md](relay/README.md)) in `[online] relay_url`;
without either, online play is off.

- **Elimination:** the host sets the lives. A rematch starts with the first player who was out.
- **X01:** the host sets the base score, the in and out mode, the max rounds and the legs, and the other sites see them. A
  bull-off (one dart per player at the board of their own site, the closest throws first, the darts stay on the board until
  the bull-off is over) or the draw decides the order. A rematch starts with the next player in the order, like a further leg.
  If a site is lost for good the match can only be ended.
- **Live:** the darts of a turn in progress show at the other sites as they land, also those set by hand, and every site shows
  the averages of all players.
- **Undo and corrections:** undo takes back the last dart, and with no dart in the turn the last turn goes on without its last dart; a
  dart of the last turn can be corrected (in Elimination also its total): the site that threw the turn does it, and the other sites
  play it again.
- **Ending:** when the host ends the match or leaves, it ends at every site at once.
- **Voice chat:** *Voice chat* in the lobby and on the TV view opens a small window: the chat of this match or one of the
  channels of the circle. Either one opens in its own browser tab, on the relay's secure page, directly between the browsers;
  a headset avoids echo.

**Breakfast Cloud.** Settings → Connections → *Breakfast Cloud* connects the board with the server: enter a name for the
board and a PIN of your own and press *Connect*. An address in `[online] relay_url` is used instead, for a server of your own. When
the server has accounts, a code and a QR code show up, which you confirm in its portal after logging in; the section then shows the
account, and *Disconnect* leaves it. A location that is still at a relay without accounts can move to Breakfast Cloud once its data
has been moved: press *Move*; the location keeps its name, its links and its circle. Everything local works without an account.

**Linked boards.** In the portal, under *Boards*, you change the name of your board and link it with others: *Link a board* gives a
link; whoever has the other board opens it and picks theirs. A match that one of them opens then shows up under *Matches of linked
locations* on the Online page of the other, which joins it without a password. A host who leaves the password empty is joinable only by
linked boards. Every page lists only the matches of its own game. Without an account you play online with the join code and a password.

A paired installation loads the scenes made in the portal every few minutes, with their sounds. They are read-only in
Breakfast, can be switched on and off and tested there, play without the internet and stay after *Disconnect*. *Bring own
scenes into the account* puts the scenes of the installation into the account, where they are edited from then on. Scenes
shared with the circle and the standard scenes stay in the installation.

A paired installation shows a QR code beside every player selection. A person who scans it with the phone picks a name in the
own account, or makes the account there, and is a player here and in the game that is being set up. No PIN is needed, a name
that exists here already is not given away.

A player who is here already is connected on the *Players* page: *Connect* shows a QR code, the person scans it and confirms it in the
account. No PIN is needed for that, only for ending it (*Connected*). All finished matches played here, the old ones too, then go to
the server, which shows each person the statistics of the own matches at every location. The board's own account sees every match
played here.

### Circle of friends

A group of friends with several Breakfast installations (clubs, homes) can form a **circle**: a finished X01 or Elimination match
goes to the installations the circle's admin chose for the players in it, so a player has his statistics, match list and
achievements on every installation he plays on, wherever the match was played. It needs the same relay as online play
([relay/README.md](relay/README.md)) and an installation that is connected (see *Breakfast Cloud* above); the
admin approves each installation once.

- **For everyone:** Settings → Connections → *Circle of friends*, shown while the installation has no account at Breakfast Cloud, has a switch for the sync, shows when matches were last sent and
  fetched and how many wait, and *Send all matches* hands over the matches played before (a large history takes some days, the relay
  limits the daily amount). Imported matches are stored like your own and earn achievements for the players the admin matched to
  local players, without a banner or a sound; other players appear as guests (`name@site`). The color of a player follows
  him to the installations that know him, the latest change wins. *Voice chat* on the Play page
  lists the voice chat channels the admin made for this installation; a click opens the channel in its own browser tab, without a match.
  A scene of your own can be shared with the circle (the switch in the scene editor): the others get a read-only copy with its sounds,
  and *Edit a copy* makes a scene of their own. The same switch on the Achievements sounds page shares the sounds you assigned to
  achievements; others use them only where they have no sound of their own, see them on that page with the name of the site and can take one over as their own assignment. Share only sounds you are free to share.
- **For the admin:** the admin area (`#admin` in the Home app, a sidebar entry appears once a relay address is stored in the
  browser) logs in to the relay with the admin password, which is stored only as a salted hash at the relay and never on an
  installation. It approves the installations (*Remove* deletes an installation with its data on the relay; one that reports back with its old identity resets its connection by itself and registers again as a new site), keeps the players of the circle, matches the players of each installation to them
  and ticks the installations that get the matches of each player. The *Voice chats* tab makes voice chat channels and ticks which
  installations see which. It also shows the sync state, the newest records, the usage
  reports and how close the relay is to the free plan of Cloudflare. *Fetch again* makes an installation fetch everything meant for
  it once more, after a rule or a match of players changed.

Matches are sent as plain JSON and the relay can read them. A site can switch the sync off at any time; what it sent stays at the
other sites. An installation with an account at Breakfast Cloud exchanges no matches this way any more: the portal brings them together
for the persons who share theirs. Shared scenes, achievement sounds and colors go on.

### Usage reports

Breakfast can report errors and basic usage anonymously, to help find problems on setups other than the
developer's. It is off by default; switch it on under Settings → Connections → **Usage reports**. A report holds the
version, the platform, the game modes played with their duration, and the errors that occur (type and code
location), sent under a random installation ID. It never holds player names, scores, IP addresses or error
messages. **Show what is sent** lists the queued and the recently sent reports. Once a day Breakfast also sends
the version, the platform and the operating system under that ID (`[telemetry] heartbeat = false` turns it off).

### Stream Deck

A Stream Deck (Elgato) or an Ulanzi D200H plugged into the computer that runs Breakfast can reset the board with one key press, for example when
it hangs after the take-out. Breakfast drives the device over USB itself, no other software is needed. Switch it on
under Settings → Stream Deck, click a key in the grid and pick its action (reset board, undo, next
player), label and color. Besides these, a *custom action* calls a route of Breakfast (any path under `/api/`) or a web address (for example a
Home Assistant webhook) with the method and body you give it: create it once under *Custom actions*, then pick it for any
key. Keep in mind that the settings of Breakfast have no login, so anyone on your network can add such an action.
A key can also show a value of the game in play instead of (or besides) running an action: the player on turn, his
remaining score (X01), lives (Elimination), points and open numbers (Cricket), the darts thrown in the turn or the round. Such a display key redraws when
the value changes and shows its label while no game runs; when an achievement is earned the display keys flash for a few
seconds.
A key can show a picture: one of the built-in symbols (reset, start, undo, next player, next game) or an image you upload
(png, jpg or webp, up to 2 MB, stored in the `streamdeck` folder next to `config.toml`); the board status stays visible as a
colored frame or background, and the grid shows the key exactly as the device draws it.
A key can be set to run only when it is held (a board reset is by default,
0.8 seconds): it shows a bar filling up while held, and nothing happens when it is let go earlier. The keys follow the board status: green when it is ready to throw, yellow around
the take-out and while it starts, red when it is stopped or disconnected; a key can also have a fixed color. Each key can show one of the icons that come with Breakfast (one for each action) or an image of your own. Until you change a key, a default layout is shown (*Load default layout* brings it back). Each key has a design editor (images and texts placed and sized on a grid, a frame, values of the game in the text), and
frames can pulse, blink or chase; *Status rules* put such an effect on every key while the board has a status, for example a
pulsing red frame while it is stopped. A key can open a folder, which has its own keys and pages. More actions: cancel the
game, switch the fun mode, play a sound of the library (or a random short one, played beside everything else), and correct a dart of the turn in play (a key per dart opens a
menu: miss, single, double or triple, then the number; the dart is set to the center of the field, as with the correction
on the TV view). The Ulanzi D200H has 13 keys and a wide key next to them, which the grid shows double width; the wide key
is well suited for a display key. The page
works without a device (it shows a 15-key grid) so the layout can be prepared first. The layout is stored in
`[streamdeck]` of `config.toml`.

- **Native Linux**: for an Elgato Stream Deck install the system library `libhidapi-libusb0`; for both devices run
  `pip install -r requirements-streamdeck.txt`. A rule for the device lets a normal user open it: put
  `SUBSYSTEM=="usb", ATTRS{idVendor}=="0fd9", MODE="0666"` into `/etc/udev/rules.d/50-streamdeck.rules`, then
  `sudo udevadm control --reload-rules` and plug the device in again. For the Ulanzi D200H copy
  `tools/99-ulanzi.rules` to `/etc/udev/rules.d/` instead (same commands afterwards).
- **Docker**: the image has the libraries; uncomment `devices` in `docker-compose.yml` to pass the USB bus through.
- Windows is not supported yet.

### MQTT

Breakfast can publish its state to an MQTT broker, for example to drive ESPHome LED strips or to feed Home
Assistant (configured in `[mqtt]`; the ESPHome config for the LED display and the Home Assistant entities are in `ESPHome/`). MQTT is optional, everything else
works without it. All topics are published under a base topic (default `breakfast`):

| Topic | Value |
|-------|-------|
| `breakfast/current/...`, `breakfast/match/...`, `breakfast/players/<index>/...`, `breakfast/board/status` | the active player and their darts, the match, the remaining score of each player and the board status |
| `breakfast/<game>/active`, `.../state` | for `elimination`, `target_battle`, `killer`, `cricket`, `field_training`, `black_belt`, `warm_up` and `checkout_training`: whether the game is running, and its full state as retained JSON |
| `breakfast/<game>/current/...`, `.../last_turn/...`, `.../events/...` | the turn in progress, the last finished turn and one-time events of the game |
| `breakfast/<game>/command` | Breakfast listens here: JSON `{"action": ...}` to start, stop, undo or correct a game |

## Updates

- **Windows**: Settings → System → **Updates** checks for a newer GitHub release, downloads it, verifies its SHA-256
  checksum and installs it. The old version is kept until the new one passes its health check, and is
  restored if it does not.
- **Docker**: the `updater` service in `docker-compose.yml` provides the same function under Settings →
  System → **Updates**: it pulls the newest release tag, rebuilds, restarts and rolls back if the new build is not
  healthy. Remove the service if you do not want self-update.

Breakfast looks for a newer release once after the start and then every 24 hours: a dot on the Settings button, a
"vX.Y.Z available" chip at the top of Settings and a one-time notice in the corner (not in the TV view, not while a game
is running, not again for a version you dismissed). Installing stays manual. `[updates] check = false` (or Settings →
System → Updates) switches the automatic check off.

With `[updates] auto_install = true` (or Settings → System → Updates → Install updates automatically, off by default) a newer
patch or minor release is installed by itself after the start and at 04:00 every day (in the `[stats]` time zone, else the
server's). It is skipped while a game is running, a new major version is only announced, and a version that was tried
before is not tried again automatically.

Before every update the statistics database is copied to a `backups` folder next to it (the last three are kept), and a
rollback puts that copy back; Settings → System → Updates shows when the latest one was made.

After an update the changes of the new version are shown once in a dialog (once per browser, not in the TV view, not
while a game is running); Settings → System → Updates reopens them.

A match of X01, a tournament, Elimination, Killer or Cricket that is in play is saved after every change. After a restart or an
update the Home app offers to **Resume** it or to **Discard** it; nothing resumes by itself, and the match goes on at
the start of the turn that was in play. The Restart and Install buttons warn when a game is running.

## Security

Breakfast has no login. Anyone who can reach its web port can watch games, start and stop them, change the
settings and restart the app. Run it only on a trusted home or club network and do not expose port 8080 to
the internet. If you need remote access, put your own authentication in front of it (a VPN or a reverse
proxy with a login). The MQTT credentials are stored in plain text in `config.toml`, so keep
that file private. To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Acknowledgements

- The calling behavior, the call keys and the voice-pack format are modeled on the darts-caller project, so
  its voice packs work unchanged.

## License

MIT, see [LICENSE](LICENSE).
