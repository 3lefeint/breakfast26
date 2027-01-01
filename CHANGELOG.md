# Changelog

## [Unreleased]

### Added
- The pages link the favicons, the iOS icon and the web manifest. (#315)

### Changed
- New logo in the header, on the About page, in the README and as the favicons and app icons: a fried egg with a dartboard. (#315)
- The name in the header is handwritten. (#315)

## [2.1.0] - 2027-01-01

### Added
- X01 tournament: practice throws before every match until *Start match* is pressed; a switch in the setup, on by default. (#303)
- Board page: *Recordings* lists the sessions with saved pictures of the dart detection and exports the chosen ones as a zip. (#185)
- Turn games: a shared base for legs to win, the bull-off and teams of equal size, with the sides and team wins kept
  in the statistics. (#235)
- Cricket with the variants Standard, Cut-Throat, No Score and Tactics, for players or teams, over legs, with a
  bull-off and an optional limit of rounds; a side that has closed everything but is behind sees the points it still
  needs. (#236)
- Cricket: a computer opponent on the five X01 stages that follows the tactics of the variant. (#237)
- Cricket statistics: marks per round, matches and legs won with team wins apart, the best turn and the 5- to
  9-mark turns, a match detail and the recent matches. (#238)
- Cricket matches go to the statistics at Breakfast Cloud, like those of the other games. (#313)
- Cricket voice calls: game on, who is up, a number closed, turns of 5 to 9 marks, leg and match won. (#239)
- Achievement White Horse: three different trebles in one Cricket turn, all of them counting. (#240)
- Achievement Nine Marks: 9 marks in one Cricket turn. (#240)
- Achievement Shutout: every number of a Cricket leg closed before an opponent scores. (#240)
- Achievement Nothing Given Away: win a Cricket match in which no opponent closes a number first. (#240)
- Cricket scene events (match start, number closed, turn of 5 marks or more, leg and match won) with default scenes, and
  points and open numbers as Stream Deck values. (#241)

### Changed
- Dart detection: clips and event pictures are only saved when *Save pictures* is on in the settings of the Board page; it is off by default, and the saved pictures can be deleted there. (#185)
- X01 tournament: a new tournament and the knockout round after a group stage wait in the tournament view until the first match is chosen. (#302)
- Settings, Connections: *Connect* and *Move* no longer ask for an address, they use Breakfast Cloud; *Connect* keeps to an address set in `config.toml`. (#307)

### Fixed
- TV view: a paused tournament no longer hides the darts thrown without a game; it is resumed on the Tournament page. (#301)

## [2.0.1] - 2026-12-29

### Fixed
- Breakfast starts without the dart detection on a processor that NumPy does not support, instead of ending at the start.
- The Docker build ignores a `frontend/node_modules` folder on the host, which broke the frontend build when it held older packages.
- Sounds are looked up by plain file names only.
- The match and tournament summaries, the achievements on the result pages, the Warm-up comparison and the list of the tournaments played no longer reload on every state update. (#284)
- X01 tournament: a won group match counts in the group table and shows its leg score at once, not only when the next match starts. (#298)

## [2.0.0] - 2026-12-27

### Added
- Settings, Connections: a Breakfast Cloud section pairs the installation with an account (code and QR code, confirmed in the portal), shows the account and unpairs it; a location at a relay without accounts can move to a Breakfast Cloud server by its address, keeping its identity. (#179)
- A relay address may carry a path (a server that serves its routes below `/api/v1`); requests are signed over the whole path. (#179)
- Players: *Connect* links a player with an account at Breakfast Cloud by a QR code, without a PIN (ending it takes the PIN): the finished matches of all game modes played here go to his statistics in the portal, the old ones too.
- The player selection shows a QR code when the installation is paired: whoever scans it with the phone and picks a name in his account is a player here and in the game being set up, without a PIN.
- A paired installation loads the scenes of its account with their sounds as read-only copies, and can bring its own scenes into the account (Settings, Connections, Breakfast Cloud); it asks for that right after the pairing.
- A player whose account was deleted shows as "Deleted player" with a short id.
- The standard scenes changed in the account are loaded too, and those changed at the installation can be brought in.
- A player with an account is called with the spoken name of the account in the voice of the active voice pack; sounds assigned to the player still play. A voice pack of the portal can have files of its own for the name, any one of them plays.
- A paired installation offers the voice packs of its account and those shared with it, loads the chosen one, keeps it up to date and plays it without the internet.

### Changed
- The dart detection from the board cameras is the source of the darts and always on; it is no longer experimental and has no switch.
- Settings: the tabs are in a new order, the cameras have their own one, *Board Cameras*; Connections shows Breakfast Cloud first, then MQTT, whose fields appear only while it is enabled.
- The default MQTT base topic is `breakfast` instead of `autodarts`, also for installations that had the old one set; the ESPHome and Home Assistant files in `ESPHome/` use it.
- The names, ids and topics in `ESPHome/` say Breakfast: Home Assistant makes the entities anew, the LED display has to be flashed again (`autodarts-led` is now `breakfast-led`).
- Settings: *Usage reports* are under Connections and have no address field; the reports go to Breakfast Cloud.
- A daily heartbeat sends version, platform and operating system; `[telemetry] heartbeat = false` turns it off.
- The Reset button of the TV views works with the dart detection.
- The page of the dart detection takes a free port when 8770 is taken and `[cameras] diag_port` is not set.
- Settings, Connections: one Breakfast Cloud section instead of Online Elimination, Location Online Settings and Breakfast Cloud; *Connect* registers the board and pairs it with the account in one go, the address may be the one the browser shows.
- The name of a board and its links to other boards are managed in the portal of Breakfast Cloud; the board shows them.
- An installation with an account no longer exchanges matches with the installations of the circle; shared scenes, achievement sounds and colors go on.
- The name of the location comes before `[online] site_name` in an online match.
- A match record can hold every game mode; the circle of friends still exchanges X01 and Elimination only.
- Python packages are pinned to exact versions: `requirements*.txt` and `updater/requirements.txt` are generated from
  `.in` files and install the same versions on Linux and Windows. (#280)
- The Docker images upgrade pip, setuptools and wheel over the older versions of the base image. (#280)
- German texts say "Circle" instead of "Kreis".
- The voice pack is chosen under Settings, Audio & Voice, Caller and counts at once, without a restart.
- The folder of a chosen standard voice pack is named after the list of the standard packs, not after the request.
- A voice pack has no names of players any more: a player is called with the spoken name of his account or a sound assigned to him, everybody else with `unknown_player`.

### Removed
- The connection to Autodarts: the account and board manager settings, matches played there, its link and its status. The old settings are removed from `config.toml` at the first start, the file as it was is kept as `config.toml.bak`.
- Start Board and Next Game (TV view, Stream Deck, REST), which only the board manager had.
- The scripts that switched a board host between the dart detection and Autodarts.
- Creating and accepting invitation codes, renaming and unlinking in the location settings.
- The voice pack editor and the recording of voice packs in the settings; packs are made in the portal of Breakfast Cloud. Files that were recorded or generated stay and can still be chosen.
- The private player names of the voice packs (`voicepack/<pack>.toml` next to `config.toml`) and their exchange in the circle of friends.

### Fixed
- The achievements on a player's profile load faster with a long history.
- The bot of an X01 match from another site is no longer stored as a guest player.

## [1.21.0] - 2026-12-21

### Added
- X01: the TV view marks the player who threw first in the leg with a bar in the player list, also for a match at the board.
- X01: a match started in Breakfast shows its rules (base score, in and out mode, legs to win, max rounds) as chips above
  the player list on the TV view, also in a tournament.
- X01 tournament: a tournament can be paused between its matches and resumed later, also after a restart; while it is paused
  the board is free for other games and the bracket stays on the Home page and the TV view. Several tournaments can be
  paused at once. (#271)
- X01 tournament: any open pairing can be chosen as the next match in the bracket, and the automatic start of the next match
  can be switched off in the setup. (#271)
- X01 tournament: a walkover for an absent player moves the other one on without a match; it is marked in the bracket, counts
  in no statistics and can be taken back until that player's next match starts. (#271)
- X01 tournament: after a won match the TV view shows the winner in a large overlay, then the winner moves into the next round
  of the bracket; the countdown to the next match starts after it. A new scene trigger "Player advances" (round, final) puts
  a sound or an effect on that moment. (#275)
- X01 tournament: optional prize money, a pot with a free-text currency split in percent over the winner, 1st and 2nd, or 1st
  to 3rd; three places add a third-place match for the semi-final losers, played over the legs of the semi-finals (after a semi-final walkover the other semi-final loser takes 3rd without it). The amounts at stake stand below the final and the
  third-place match, and after the tournament next to the players who won them. Lines connect the matches of the bracket.
  (#274)
- X01 tournament: a summary after the final on the Home page and, behind a button, on the TV view, also opened from the
  list of tournaments played, with the places and prize money, the figures
  of every player over the matches played (matches won, average, highest turn, highest checkout, 180s, best leg), the best
  of each kind and the walkovers, which count in none of the figures. The summary and the bracket can be saved as an image.
  (#272)
- X01 tournament: a group stage before the knockout round. In the setup the format "Groups + knockout" draws the players
  into a chosen number of groups of 3 to 6; everyone plays everyone in their group over its own number of legs, and the best
  1 or 2 of each group move on. Each group has a table with matches, wins, losses, legs, leg difference and average (ranked
  by wins, leg difference, the matches among the players who are level, then the average; players still level play one
  deciding leg together when it decides who moves on or who is 1st and 2nd). The bracket shows the group places until the
  group stage is over; group winners get the byes and the places cross over (1st A against 2nd B, 1st B against 2nd A).
  The scene trigger "Player advances" fires once for a player who is sure to move on out of the group. The summary and the
  bracket picture show the final group tables. Pause, choosing the next match and walkovers work in the group stage too.
  (#273)

## [1.20.0] - 2026-12-19

### Added
- Dart detection: a Diagnostics button on the Board page opens the diagnostics page of the detection, passed through by
  Breakfast under `/diagnostics/`, so it opens from every device and on Windows. (#270)
- Dart detection: a camera that has moved or turned is found by the offset of the double ring in mm, from the shift and the
  rotation of the empty-board picture; the threshold is a Board page setting (default 3 mm). A camera whose picture cannot be
  matched on three empty boards in a row is named as well. (#268)
- Dart detection: the camera warning pops up on the TV screen, also during a match, with OK and "Recalibrate camera N"; after OK
  it comes back only when another camera moves or an offset grows by 3 mm more. (#268)
- Dart detection: auto calibrate of a single camera, from a button in the fine adjustment (only that camera's points move) and
  from the camera warning on the Board page and the TV screen (saved and used at once); the other cameras and the ring radii stay
  as they are. (#269)

### Changed
- Dart detection: the camera warning on the Board page names every moved camera with its offset in mm and stays until the camera
  is recalibrated or "The calibration still fits" is pressed; the two pixel levels are gone. (#268)

## [1.19.0] - 2026-12-18

### Added
- Dart detection in the Windows build: the cameras are chosen by their USB port like on Linux, their resolutions are
  found by trying the common sizes, and exposure and white balance work with DirectShow. (#187)
- Dart detection: the Corrections section on the Board page shows the total next to a counter since the last reset, with a
  Reset counter button; each reset keeps the closed period in `resets.jsonl`. (#258)
- Dart detection: a resolution per camera in the camera settings, from the sizes the camera offers; a calibration is kept per
  camera and resolution and comes back when a camera is switched back. Without one the detection pauses and the Board page
  says which camera needs calibrating. (#231)
- Dart detection: a setting to look for the darts in the whole picture instead of the one made 800 pixels wide. (#231)
- Dart detection: a "Snap to the wires" switch in the fine adjustment; with it a point that is let go snaps onto the middle of
  its wire (or the edge between the fields where no wire is seen), Shift while dragging places it freely. (#232)
- Dart detection: an "Eight wires" switch in the fine adjustment gives the wires 18|4, 15|2, 7|16 and 9|12 points too. (#232)

### Changed
- Darts on the board are a small dot at the exact spot with the number or avatar in a badge beside it on a thin line; the
  badges of a group point away from it and never cover a dot or another line. The single-player games show the dart number
  in the badge instead of the points or the tick. (#255)
- The correction board shows the darts of the turn as dots with their number, the dart being corrected with a ring; on
  the bull-off it shows the other players' darts with their avatar. (#255)
- Dart detection: auto calibrate looks for the board anew in every camera's picture instead of starting from the old
  calibration, so it also works after a camera was swapped or moved; it takes the direction of the 20 from the old
  calibration and asks for a click on the 20 where that does not fit. (#231)
- Dart detection: saving the cameras, their resolutions or the detection setting restarts only the dart detection, also
  during a match. (#231)
- Dart detection: the tip of a dart is found at the edge of its point instead of where the change fades out, so each camera
  no longer puts it 1 to 2 mm too close to itself. (#230)
- Dart detection: where the point of a dart fades over a dark ring or ends at a wire, the tip follows the pieces of the
  point along the shaft; a camera uses that tip only where it lies closer to the other cameras' tips. The diagnostics page
  shows that tip and its line per camera and whether it was used. (#230)
- Dart detection: each dart point is corrected for the height of the calibrated plane above the board surface, which moved
  it towards the camera that saw it. The height starts at 1.0 mm, is estimated from the counted darts and saved with the
  calibration; auto calibrate sets it back to 1.0 mm. (#249)
- Breakfast Cloud: a guest of another site that cannot be merged into its local player is named once in the log after a
  start instead of every five minutes.
- Dart detection: the Board page counts a dart that was not corrected as right and shows the corrections per counted dart,
  also by distance to the wire. (#227)

### Removed
- Dart detection: confirming an uncertain dart, its mark on the dart boxes and the board, the Stream Deck actions "Confirm
  dart 1-3" and the two "Uncertain ..." settings; a saved Stream Deck key with a confirm action is left empty. The uncertain
  flag is still written to the log of counted darts. (#227)
- The "Mark" button in the X01 and Elimination TV views; the Stream Deck action stays. (#227)

### Fixed
- Dart detection: the detection process ends by itself when Breakfast was killed or crashed, and Restart and an update end
  it first, instead of it keeping the cameras and running on. (#266)
- Dart detection: when all cameras put a dart in the same field, that field counts, also where the point fused from
  them lies in another. Each time this happens, a line is written to the log. (#247)
- Dart detection: auto calibrate no longer reports a board that is clearly in the picture as not found. (#250)
- Dart detection: the first setup opens the cameras chosen by USB port. (#231)
- Dart detection: auto calibrate puts the rings on the middle of the wires instead of on the strongest edge next to them,
  which put the inner wires of the treble and double ring about 1.5 mm too far in. (#251)

## [1.18.1] - 2026-12-05

### Fixed
- Killer: the bull-off sets the whole order by distance, the closest one first, and players tied for any place throw
  again for it; the numbers and the game follow that order. (#242)
- X01: an undo of a turn whose darts were pulled before the third goes on at the empty place and keeps the darts that
  counted, instead of taking the last counted dart back as well. (#228)
- Dart detection: every correction reaches the detection as a correction of the detected dart, also after the darts were
  pulled, after an undo and on the page of a finished game; a dart entered by hand is stored as a dart that was not
  detected, and Elimination no longer stores a correction of the last turn as one. (#225)
- Dart detection: the takeout is recognised as soon as the board is empty, also when pulling the darts moved the board a
  little, instead of holding the board for several seconds; a dart beside the board goes with the takeout. (#226)
- Dart detection: two darts that land before the board is still again are both counted, each at its own place; the second
  one is marked as uncertain. (#229)
- Dart detection: a dart that sticks in the surround and shakes it is counted as an uncertain miss at once instead of
  blocking the board, so a dart thrown right after it is counted too; a dart that sticks beside the board is counted as a
  miss after two looks, also when the change is small; a counted miss stays until the darts are pulled; the takeout is
  recognised once the board and the surround are empty, also when the surround moved. (#233)
- Dart detection: light that changes (the exposure following a flight close to a camera) and the shine of the surround no
  longer block the board as a hand; a turn of misses only is taken out after the darts were pulled. (#233)
- Dart detection: a dart in the surround is counted as an uncertain miss also when one camera puts it just beyond the double ring
  or when only one camera sees it. (#233)

## [1.18.0] - 2026-12-02

### Added
- Scenes: Ctrl+C copies the selected nodes with the connections between them, Ctrl+V pastes them at the pointer, also
  into another scene. (#152)

### Changed
- Texts and messages say "Breakfast Cloud" instead of "relay". (#180)
- Scenes: a switch on the achievement picks its achievements by name for each output; the compare node no longer offers
  the facts that are names. (#149)
- Elimination: players who are out stay in the list, dimmed below an *Eliminated* line, first out first; the crown
  stays with the player(s) with the most wins until the match ends. (#170)
- Elimination: the computer opponent uses the five stages of X01 and aims at the field with the best chance to beat the
  total when that chance is clearly higher; once the total is beaten it aims at the triple 20. (#151)
- Killer: the computer opponent uses the five stages of X01, throws anywhere on the board for its number and, as a
  killer, goes for the other killers first, then for the most lives, drawing among equal rivals once per turn. (#164)
- Killer: the setup is grouped into order, number, becoming a killer and special rules; a player can also become a
  killer with 2 singles in one round or 3 singles across rounds, and a triple on another player's number can swap
  that player's killer status or give them a life. The rules are stored with the game; the TV header shows only
  the game name. (#213)
- Killer: players who are out move below an *Eliminated* line on the TV view, first out first.

### Fixed
- Scenes: *Tidy up* puts the follow-ups of a switch to its right, in the order of its outputs, so no connection runs
  behind a node. (#150)
- Phones: the header, the achievement banner and the nine live game views fit the screen; the game views share one
  layout, stack on a phone, and Cancel stays reachable by scrolling. (#168)
- Online: an X01 lobby starts as X01; the request that opens the lobby names the game and its rules. (#181)
- Computer opponent: after an undo or a correction while it is up, the bot waits until *Next player* or *Continue bot*
  releases it; an undo during its throw stops it and takes back its darts. (#165)
- Elimination and Killer: the darts of the computer opponent show on the board while it throws.

## [1.17.0] - 2026-11-29

### Added
- Killer: before the game the box *Enter a dart* sets a dart by hand for the player who is up, or corrects the dart of their visit that is on the board; a dart set by hand leaves the screen at once, as a pulled one does. (#211)
- Ulanzi D200H support next to the Elgato Stream Deck: the same Settings tab, layouts, status colors, holds, folders and actions work with its 13 keys and the wide key (shown double width in the grid); `tools/99-ulanzi.rules` is the udev rule for it. (#201)
- The cameras of the dart detection are named by USB port in `[cameras] ports` instead of `/dev/videoN`; `GET /api/detection/cameras` lists the three cameras and the ones plugged in, with a picture of each. The settings page lets you choose which camera is camera 1 to 3, and a pop-up on opening Breakfast with the detection on tells when a camera is missing. (#197)
- X01: the live view shows the dart that busts in its dart box, marks only that box red and shows the turn total as 0. (#182)
- X01: the live view shows the round above the turn total and the darts of the leg, each dart once, in a Darts column of the player table too; the Avg column is no longer hidden on a phone. (#169)

### Changed
- Killer: a dart before the game is corrected by setting it again with the entry box; the last-throw correction before the game is removed. (#211)
- Killer: before the game the next player throws when the darts of the visit are pulled, as in the X01 bull-off; a dart that landed counts at once. (#211)
- Killer: the live view lists the player who is up first, the others follow in turn order; a killer's number stays visible, the KILLER tag sits beside it. (#211)
- Linux installer: the cameras reach the container through the folder `/dev/breakfast-video/`, which the udev rule fills with one node per camera, named after its USB port without the bus number. The container starts with or without cameras and sees one that is plugged in later; the installer no longer asks to unplug them. (#197)
- Undo in Killer takes back one dart at a time like in X01: the last dart of the turn in progress, or with no dart in the turn the last turn goes on without its last dart, also the one that ended the game; what a dart did is announced again when a new dart does it (a bot's turn goes as a whole) (#158).
- Undo in Target Battle takes back one dart at a time like in X01: the last dart of the turn in progress, or with no dart in the turn the last turn goes on without its last dart, also the one that ended the game (#159).
- Undo in Field Training takes back one dart at a time like in X01: the last dart of the turn in progress, or with no dart in the turn the last turn goes on without its last dart, also the one that ended the run (#160).
- Undo in Black Belt takes back one dart at a time like in X01: the last dart of the turn in progress, or with no dart in the turn the last turn goes on without its last dart, also the one that ended the run (#161).
- Undo in Warm-up takes back one dart at a time like in X01: the last dart of the turn in progress, or with no dart in the turn the last turn goes on without its last dart, also the one that ended the run (#162).
- Undo in Checkout Training takes back one dart at a time like in X01: the last dart of the attempt in progress, or with no dart in the attempt the last attempt goes on without its last dart, also the one that ended the run (#163).

### Fixed
- Dart detection: with the own detection on, Breakfast no longer asks the board manager address for its status about every two seconds; the status is asked once per new connection to a board manager. (#202)
- Stream Deck: the first press of *Play Random Sound* after a start plays at once; the lengths of the library are kept in `.lengths.json` in the sound folder, and only new or changed files are measured, in the background. (#203)
- Killer: before the game, the darts of a visit and its lines (bull-off distances, start, numbers) leave the screen when the darts are pulled; the calls and events still go out. (#211)
- Killer: when the bull-off is decided its darts leave the board, so the start shows no dart of the bull-off any more. (#211)
- Killer: before the game, when the board reads the dart thrown for a number again while it is still in and finds another field, the corrected dart counts, as a correction by tapping already did. (#211)
- Linux installer: switching to the own dart detection also disables the board manager service and switching back enables it again, so the mode chosen last is the mode after a reboot; `breakfast-mode.sh status` shows whether it starts at boot. Run `install.sh` again to update the polkit rule. (#198)

## [1.16.0] - 2026-11-27

### Added
- Stream Deck: a default layout comes with Breakfast and applies until a layout is saved; the first change of a key saves it as your own, and *Load default layout* under Settings → Stream Deck brings it back (`POST /api/streamdeck/default`).
- Stream Deck action *Play Random Sound*: plays one sound of the library shorter than 5 seconds in the background, without waiting for or cutting off the calls.
- API: `GET /api/scenes/sounds` lists the sound library without the scenes.
- SCENES.md is the technical reference for scenes: every node with its fields and limits, the triggers with their facts, the REST routes and examples, so that scenes can be made through the API. The Swagger UI of the API is served at `/docs`, with the routes in groups (Scenes, the games, Players, Stats, Voice pack, Circle, Admin, ...), and the body of a scene is described in `/openapi.json`.
- Stream Deck display keys show a value of the game in play (the player on turn, remaining score, lives, darts of the turn, round) and flash when an achievement is earned; they are set per key under Settings → Stream Deck (`show`). (#109)
- A Stream Deck key can show a picture: a built-in symbol (reset, start, undo, next player, next game) or an uploaded png, jpg or webp (`image` of a key, files in the `streamdeck` folder next to `config.toml`, `/api/streamdeck/images`); the board status shows as the frame or background color and the key grid shows the key as the device draws it. (#108)
- Custom actions for Stream Deck keys: a key can call a route of Breakfast or any web address with a method and a body, created under Settings → Stream Deck → Custom actions (`[[streamdeck.actions]]`, `actions` of `PUT /api/streamdeck`). (#107)
- A Stream Deck key can be set to run its action only when it is held (default for Reset Board: 0.8 seconds); a bar fills up on the key while it is held and a shorter press does nothing. (#110)
- Stream Deck keys: a Stream Deck plugged into the computer that runs Breakfast resets or starts the board, undoes a dart or skips a player or game, and its keys show the board status (green when ready to throw, yellow around the take-out, red when stopped). The keys are set up on the new Settings → Stream Deck page (`[streamdeck]`, `GET`/`PUT /api/streamdeck`); Linux and Docker, Windows not yet. (#106)
- A Stream Deck key has a design editor under Settings → Stream Deck: image and text layers placed and sized on a grid with the mouse, a frame with color and thickness, and values of the game as `{player}`, `{remaining}`, `{lives}`, `{darts}`, `{round}` in texts (`design` of a key, `POST /api/streamdeck/preview`). (#106)
- Stream Deck effects: a key can pulse, blink or chase a colored frame (color, speed, thickness), and status rules put an effect on every key while the board has a status, for example a red pulsing frame while it is stopped; a key can ignore the rules (`effect`, `ignore_override` of a key, `[[streamdeck.overrides]]`). (#106)
- Stream Deck folders and pages: a key can open a folder with its own keys and pages; the keys for going back and paging are set automatically, and a layout with more than one page gets page keys (`folders`, `page` of a key, `[[streamdeck.folders]]`). (#106)
- Stream Deck actions: Cancel Game, Fun Mode (on or off, the key shows which), and Play a sound for each sound of the library; custom actions pick their route from a list of the routes of Breakfast and can send a body to a route. (#106)
- Stream Deck: three keys correct dart 1, 2 or 3 of the turn in play in two steps, miss, single, double or triple and then the number, with page keys on small devices; the dart is set to the center of its field. (#106)
- Stream Deck keys can use 17 icons that come with Breakfast (one for each action, in one style with a green to teal gradient); they are picked under *Icons* in the image list of a key and in the design editor, and an uploaded image of the same name replaces one. Choosing an action sets its icon, the keys for going back and for paging use them, and a picture with a transparent background sits on the color of the key.

- Invitation as a QR code: *Create invitation* shows the code as a QR code above the text (rendered by Breakfast, no network call), so a phone can scan it and copy the text. (#166)
- Admin area: the new tab *Linked locations* shows the approved sites as a table where the circle admin ticks which pairs are linked; a link set there works like one from an invitation and shows as *Set by the circle admin* in the list of linked locations, links from an invitation are marked in the table, and the tab order is Sites, Linked locations, Voice chats, Players, Sync, Reports, Usage (`GET /admin/links`, `PUT /admin/links/<a>/<b>`, `source` of a link). (#166)
- Experimental dart detection from the board cameras (`[cameras] enabled = true`): Breakfast reads the three USB cameras itself instead of the board manager of Autodarts, follows darts and takeouts, and serves a diagnostics page with live pictures, the last events and an automatic calibration on the empty board. The Board page of Breakfast shows the same (instead of the link to the board manager), the top bar and the TV view show the state of the cameras, and Reset board takes a new empty-board picture; clips of the movement at the board are recorded for analysis, the calibration shows its progress, the board model can be adjusted by hand (17 points per camera with a magnifier, fitted to all of them; the previous model can be taken back), and a dart the detection is not sure about is marked on the TV view for a tap to confirm or correct (every correction is stored as a label).
- The diagnostics page of the dart detection shows what the detection sees: per camera the changed pixels, the biggest blob, the line of the shaft and the tip, where every camera and all together put the dart, the measured movement and what the last look came to; live, and held for the last dart, block or unclear change (#46).
- The dart detection compares the pictures at the same brightness, so a camera whose exposure steps when a dart lands no longer blocks the board and loses the dart; a dart that sticks next to a counted one with its tip hidden from some cameras is counted at the point next to that dart and marked as uncertain; and a takeout that was read as one dart pulled out no longer leaves the other darts counted on an empty board (#46).
- The diagnostics page of the dart detection shows a board for each dart since the board was last empty, with the point of every camera, so the first dart of a turn can still be checked after the third (#46).
- A dart that lands less than 2 mm outside the board is marked as uncertain on the TV view like one next to a wire; a miss far outside is not (#46).
- The dart detection keeps a log of every counted dart, the Board page shows how many were counted and how many nobody looked at, and a dart entered by hand that the detection never counted is stored as a label of its own (#46).
- The Board page lists what the corrections and confirmations say about the dart detection: darts looked at, wrong ones, how many of them were marked uncertain, the distance to the pressed spot, the kinds of mistakes and the share of wrong darts by distance to the nearest wire.
- The dart detection counts a dart that the picture shows against the empty board but the count missed, once two cameras put it at the same place in two settled looks in a row; it is marked as uncertain (never more than three darts).
- The dart detection logs a blocked board that lasted 3 seconds or more or was taken as it is (duration, why, changed area per camera and look, the reference picture and the first picture), records clips while the board is blocked, and the top bar and the TV view show "Cameras blocked" at once (the TV header also glows yellow) while it lasts (#46).
- The dart detection no longer blocks a still board when the cameras put a small change at different places (a flight turned by a bounce): the picture is taken as it is and nothing is counted until two cameras show a dart. With a bigger change the wait now ends after about 6 seconds, which it never did for cameras that disagreed (#46).
- A dart that bounced off can be reported with a Bouncer button on the X01 and Elimination TV views and a Stream Deck key: it takes its place in the turn as a miss, so the next dart that sticks is the next one; a Mark key says that something was off at this moment, and Confirm keys for dart 1 to 3 pulse while the detection doubts that dart. Both are stored as labels with the session and the clip (`POST /api/detection/bouncer`, `/api/detection/mark`) (#46).
- A camera that an arm covers is left out instead of blocking the board: the dart is counted from the other cameras (marked as uncertain), a blocked board is taken as it is after 6 instead of 12 seconds, and a dart that landed during the block is counted afterwards (#46).
- A counted dart of the dart detection records how long the board moved before it, how long it was still and how long the look took.
- The dart detection compares the picture of the empty board with the one taken when the model was made and warns on the Board page and in the top bar when a camera has moved by 2 px or more; a button takes the current empty board as the new reference.
- The Board page has a Settings section for the tracker of the dart detection (still time, movement threshold, when a dart counts as uncertain, the recount of missed darts) with ranges; a change is kept and wins over `config.toml`, a button goes back to it. Old sessions of event pictures are removed at the start (the newest 10 and at most 2 GB are kept).
- The Board page can fix the exposure and the white balance of the cameras of the dart detection (0 keeps the camera's automatic) and shows the brightness of each picture.
- Service files for running the dart detection on the board host in place of Autodarts: starting one stops the other (the way back to Autodarts), the cameras are found by USB port at every start, and the user of the host may switch without a password.
- The installed Breakfast of the board host can switch between its own dart detection and Autodarts with one command (`breakfast-mode.sh`, a compose override for the cameras) (#46).
- Linux installer for the dart detection (`tools/detection_host/install.sh`): fixed camera names by USB port, the compose override, and two desktop shortcuts that start Breakfast with its own dart detection or with the board manager and show a window when it fails; Autodarts version 1 and the user unit of version 2 are switched, the Desktop app has to be quit by hand. The cameras are now `/dev/breakfast-cam0` to `2` (#186).
- Settings → Connections has a switch "Dart detection (experimental)" for `[cameras] enabled`; it needs a restart and is refused while a match is running; a camera that the board manager holds shows "in use by another program" and a missing one "not found" (#183).

### Changed
- Undo in X01 takes back one dart at a time: the last dart of the turn in progress, a dart still on the board is not counted again; with no dart in the turn, the last turn goes on without its last dart, also the one that won the match (a bot's turn goes as a whole); in an online match the other sites follow (#156).
- Undo in Elimination takes back one dart at a time like in X01: the last dart of the turn in progress, or with no dart in the turn the last turn goes on without its last dart, also the one that ended the match; the outcome that the third dart announced is announced again with the new third dart (#157).
- Undo on the TV view no longer asks for a confirmation in Elimination, Killer, Target Battle, Field Training, Black Belt, Warm-up, the tournament and the X01 bull-off, like in X01.
- The diagnostics page of the dart detection has the tabs Live, Darts and Problem: Live marks a change in the camera pictures, Darts marks every dart of the turn in its own color on one picture per camera, Problem shows the last blocked or unclear change.
- The texts of the Board page, the dart detection setup and its settings use one term per function: Auto calibrate, Manual calibration, Reset board, Darts detected, Reload camera, Restore defaults.
- Admin area: *Remove* on the Sites tab deletes a site with its records, shared scenes, sound files, links, invitations and open matches, for approved and unapproved sites alike; a site that reports back with its old identity resets its connection by itself, keeps its local data and shows the registration form again with a note. (#167)
- Resetting and starting the board go straight to the board manager when `[direct] board_manager_url` is set, also without an Autodarts account, so a Stream Deck button can call `POST /api/control/reset-board` and `/api/control/start-board`. (#106)
- The dart detection takes the median of the cameras for the field and the position of a dart instead of the weighted fusion, which was wrong more often on the reviewed throws.
- The dart detection marks a dart that fewer than all three cameras saw as uncertain, so it is shown for a tap to confirm.
- The dart detection takes the lower end of the shaft as the tip of a dart (a line fitted to the dart) instead of the lowest changed pixel, so a shadow or a speck beside the tip no longer moves it (#46).
- First setup of the dart detection at a new board: without a board model the Board page lets the detection look for the board in every camera's picture, you click on the 20 in each picture and it makes the model; the detection then starts without a restart. (#184)
- The automatic calibration of the dart detection also finds the board from a model that is up to a tenth too small or too large, where it used to stay on the ring next to the right one; it refuses a fit only when a reference point would have to move more than 50 px. (#184)
- A dart close to a camera (in the number ring) that fills as much of the picture as a hand no longer blocks the board: it is counted once all cameras that see it put it at the same place in two looks in a row, marked as uncertain (#46).
- A dart that sticks beside the board (in the surround) no longer blocks it: when every camera puts the change off the board and it stays the same for about a second, it is counted as a miss, marked as uncertain, and goes with the takeout (#46).

### Fixed
- X01 checkout hint: the TV view shows the standard route from the checkout chart only when the darts left in the turn can finish it, under every Out mode and not before the first valid dart of a Double In; the bogey badge appears only for scores no three darts can finish. (#155)
- Stream Deck: a device that was unplugged or stopped answering is dropped after three failed writes, logged once instead of once per key and tick, and Breakfast connects to it again when it is back. (#154)
- Stream Deck keys: Undo and Next Player work in games started in Breakfast (X01, Elimination and the others), not only in matches started at the board; a Reset Board key becomes a Start Board key while the board is stopped; the board status "Stopped" shows red like in the TV view; new and unused keys are black. (#106)

## [1.15.0] - 2026-11-04

### Added
- Scenes: the Test button draws the way the test went on the canvas: the nodes and connections that ran are green, the node where the flow stopped (a condition whose answer has no connection, or a step that could not run) is red, with the output it took marked; the reason of a step that could not run is its hover text (#125)
- Scenes: a condition "Combine" answers yes or no for 2 to 6 checks (a fact compared with a number, a chance, players, an achievement): yes when all, any or none of them hold (#144)
- Scenes: the trigger "Dart thrown" gives the points of the turn so far (with this dart) and the points of dart 1 and dart 2 as facts for conditions and switches (#143)

## [1.14.0] - 2026-11-04

### Added
- Docker: both services can run as a normal user with `BREAKFAST_UID`, `BREAKFAST_GID` and `BREAKFAST_DOCKER_GID` in `.env`; without them they run as root as before (#104)
- A test build copied with `git archive` shows its branch under the version in the sidebar (`build` in `/api/health`), read from the untracked file `breakfast/build_info.txt` (#139)
- An achievement list in Settings, next to the Dev tab and opened the same way (five taps on the version number): every achievement with the condition that earns it, in both languages, with its badge, search and filters for game mode, difficulty, event or counter, and secret, live or practice.
- Scenes: Settings → Audio & Voice → Scenes draws what happens at a special moment of an X01 or Elimination game as a flow of triggers, conditions (a value compared with a number, a chance in percent, a player) and actions (a call of the voice pack, a sound of the sound library, confetti, a flash or a banner on the TV view, a wait). The calls X01 (except the call of each dart) and Elimination make by themselves are standard scenes, listed under the title of their game, that can be edited and set back to the original; a sound of a scene can replace the standard calls of its moment. A condition has a yes and a no output (if / else, else if), and a flow can pick one of its next steps by chance (with weights), let a step through once per match or leg (also per player), ask whether the player has earned an achievement (from a tier on) and ask for the fun mode, a switch among the caller settings (`[caller] fun`). X01 scenes can start at every dart (number, multiplier, points). The sounds have their own tab (Settings → Audio & Voice → Sounds): an uploaded file (mp3, wav, m4a, ogg, flac) opens in an editor with a waveform, two marks to cut, a fade in and out, each with a curve (presets or a free control), set with a handle on the waveform (Shift for fine steps) or a number field, and playing from any point, and every sound is brought to the same level when saved (the mean of its loudness and its peak), with a level control of -6 to +6 dB for a single sound; files of the library can be edited again and renamed (scenes that play them follow); the sounds of the achievements are managed there too, in place of the file list of the Achievements tab. A sound step can be set up to 120 % volume. The Test button of a scene plays through the Settings page itself when no audio page is open, and shows its effects too. The editor of a scene can fill the whole window, zooms (Ctrl + wheel, buttons, fit), moves its view by dragging the background and moves several selected nodes together (Shift + click or a frame drawn with Shift); the fades of a sound have a curve handle on the waveform, and the waveform zooms (Ctrl + wheel, buttons, a position slider, drag to move), a click outside the cut plays the cut and the space bar starts and stops it. Connections are removed with a double click, a middle click or the cross on a selected one, a node with a middle click, Ctrl+Z and Ctrl+Y undo and redo the flow, and a condition on a switch such as the fun mode asks yes or no and warns when the trigger gives no value for its fact. A test names the step that could not run and why, and keeps its own sound off when an audio page plays it. (#125)
- Scenes: a sound step can hold several sounds with a weight each and plays one of them by weight every time (#132)
- Scenes: a switch node takes one output by the value of a fact (a player) or by a band of a number (a score up to 10, up to 15, ...), with an "otherwise" output; it grows with its outputs, up to 18 (#131)
- Scenes: of the scenes of the user only the first in the list that plays on the voice channel at a moment speaks, the voice steps of later ones are skipped; scenes can be moved in the list, and an "i" in the editor names the earlier scenes that can take the voice first (#133)
- Scenes: a trigger "Achievement earned" with the id, tier, difficulty (1 to 5), secret and first of the achievement; a sound of a scene marked as replacing keeps the assigned sound of the achievement out (#134)
- Scenes: a sound step can create speech from a text: a voice of the voice-pack plans, speed and pitch, a preview, saved as a file of the sound library (#136)
- Sound editor: Auto trim proposes the marks and fades; optional low cut, noise reduction and compressor, tried with Listen with effects before saving (#138)
- Sounds: a Record button next to the upload records with the microphone in the browser (start, stop, level meter) and opens the recording in the sound editor; it needs https or localhost (#137)
- Players: Name sounds assigns one or more sounds of the sound library to a player as their name call, picked or recorded in the browser; they join the voice-pack file of the name and one of all is played at random, also for `{player}` in scenes (#141)
- Voice Pack: Record lists every key of a group with the text to read, a counter and a filter for the missing ones, and records your own voice per key in the browser (cut and faded automatically, another recording is the next variant, record again, adjust in the sound editor, delete, Space starts and stops, Record next missing); recorded files are marked and never overwritten by generating or saving an entry, and a copy of a plan makes a pack for recordings (#140)
- Scenes: a scene of your own can be shared with the circle; the other installations get it as a read-only copy marked with the name of the site, with the sounds it plays (2 MB each at most), and "Edit a copy" makes a scene of your own from it. Changing or deleting the scene changes or removes the copies; a step that cannot run on a site (a sound, a call or a player that is missing) is marked on the copy. (#126)
- Achievement sounds: the sounds assigned to achievements can be shared with the circle; the other installations use a shared sound for an achievement they have no sound of their own for, an own assignment or file always wins. The Achievements page lists a shared sound with the name of the site and can take it over as an own assignment. (#127)

### Changed
- Admin: the login stays across reloads of the page (kept in the browser tab until it runs out or Log out), and only failed logins count towards the limit of 5 per 15 minutes (#124)
- Achievements that can be decided during a match are announced when the dart is thrown (a bullseye with the dart, a 180 or a Shanghai with the third dart) and not when the darts are pulled, in X01, Elimination, Target Battle and Killer (#135)

## [1.13.0] - 2026-10-31

### Added

- Relay protocol version 4: the relay knows X01 matches (the rules in the lobby, the play order of the bull-off, the order of a rematch), so the relay and all sites need this version. (#122)
- Online X01: the Online tab of the X01 page plays a match with players at other sites, with the rules set by the host, the bull-off, the darts shown live at every site (also those set by hand), the averages of all players, undo and the correction of a dart of the last turn. (#122)
- Voice chat channels for the circle: the admin makes channels and ticks per installation who sees them in the new Voice chats tab, an installation that loses its tick leaves the channel at once, and a Voice chat page on Home opens a channel without a match. The voice chat button of an online match offers the chat of the match or a channel. (#123)

### Changed

- An online match that the host ends or leaves ends at every site at once; nobody has to close it by hand.
- The darts of the bull-off stay on the board with the avatar of their player until the bull-off is over.
- The log tells the steps of an online match: opening and joining the lobby, the players and rules, the start, the end with its reason and every lost connection, at the installation and at the relay.
- The online lobby has no ready button any more: the host starts the match when the players are there.
- Online Elimination: a *Random order* switch draws the order when the match starts, instead of a Shuffle button that showed it beforehand; the arrows appear when it is off, and after a rematch it is off with the order of the rematch.
- X01: the players of the bull-off throw in a drawn order, and a rematch starts with the next player in the order, like a further leg, without a new bull-off.

### Fixed

- A dart set or corrected by hand in an online Elimination match reaches the other sites at once, not only when the turn ends.
- The copy button of an invitation code copies over plain http too, where the browser has no clipboard API.
- Taking back the turn that ended a match no longer leaves the board count of its darts behind, so the next turn is read from an empty board and the sites stay in step. (#116)

## [1.12.1] - 2026-10-25

### Fixed
- A turn has at most three darts: a dart entered by hand that finds the turn full takes the place of the dart there, so the turn is sent to the other sites of an online match. (#119)
- Guests of other sites are not merged into local players while any game is in play, an online match included. (#120)

## [1.12.0] - 2026-10-25

### Added
- The Sites and Sync tabs of the admin area show the newest version in the circle and mark a site that runs an older one. (#103)
- The newest events of the admin reports show the installation id. (#103)

### Fixed
- An unreachable dartboard is logged once when the connection drops and once when it is back; the retries stay at debug level and back off from 3 to 60 seconds. (#112)
- The connection to the local board follows the same rule, and the error line the WebSocket library writes on every failed connect is no longer logged. (#112)
- A match both sites played online and the relay took from the other one counts as delivered: "Send all matches" and a second close do not queue it again. (#114)
- A guest of another site stored by an online match becomes the local player the admin mapped him to, with his matches, wins and achievements; this waits while a match is running. (#115)

## [1.11.1] - 2026-10-23

### Changed
- The reports of the admin area open on the last 7 days instead of 30 and have an option for the last day; one installation reads "1 installation" in the sentence and in the tables.

### Fixed
- The matches imported from another site before an imported match counted whatever its start are evaluated for achievements once, at the first sync after the update; "Fetch again" skips records that are already stored and never did. (#99)

## [1.11.0] - 2026-10-23

### Added
- The color and the private voice entries of a player follow him to the installations of the circle that know him: a change is sent to the relay (`PUT /circle/profile`, `relay/migrations/0006_circle_profiles.sql`) and taken over by the other installations, the latest change wins. Only the text of a voice entry travels, the voice files are made again at each installation. (#101)
- Breakfast generates the missing voice files of the active voice pack by itself every 10 minutes (`[audio] auto_generate_minutes`, `0` switches it off), the same as generating without force in the Voice Pack tab. (#102)

### Changed
- A match imported from another site counts for the achievements whenever it started, also before the achievements start of this installation. (#99)
- The Players and Rules tabs of the admin area are one table: a row per circle player, a column per site, a tick for the sites that get the matches of the player and a select for who he is at that site (choosing a name ticks the cell). The reported players no circle player stands for yet are listed per site. (#98)

### Fixed
- A voice file generated while Breakfast runs is played without a restart, also for a name that was looked up before its file existed. (#102)

## [1.10.0] - 2026-10-22

### Added
- The circle can catch up on the past: Settings → Connections → Circle of friends has Send all matches, which queues every finished match the circle does not have yet (the outbox sends them in rounds and waits for an hour when the relay says it is too many, so a large history takes some days), and the Sites tab of the admin area has Fetch again, which makes a site fetch all the records meant for it again after a rule or mapping changed (`relay/migrations/0005_circle_refetch.sql`). A match in which no player is a player of the circle is no longer sent. (#95)
- A match imported from another site counts for the achievements of the local players in it, like a match played here, but nothing is announced: no banner and no sound. Matches that started before the achievements start of this installation still do not count. (#26)
- The admin area has a Usage tab that shows how close the relay is to the free plan of Cloudflare: Worker requests, D1 rows read and written and database size, R2 Class A and B operations and storage, each against its limit. The relay reads them from the GraphQL Analytics API (`GET /admin/usage`, secrets `CF_ACCOUNT_ID` and `ANALYTICS_API_TOKEN`); a figure the API refuses shows its error and leaves the others. (#94)
- A registered installation takes part in the circle of friends: it reports its players to the relay, fetches the mappings the admin made, sends the record of every finished X01 or Elimination match (and a deletion record when it is deleted) and pulls the matches meant for it (the relay's config also lists the mappings of every site), which it imports with the players the admin mapped as local players and the others as guests. This runs in the background at the start, every 5 minutes and after a match ended (`breakfast/circle_sync.py`, `circle.json`, outbox with retry). Settings → Connections shows the state and a switch. (#92)
- An admin area in the Home app (`#admin`, with a sidebar entry once a relay address is stored in the browser) for the admin of the circle: log in to the relay with the admin password, approve and remove sites, add circle players, map the players of a site to them, tick the rules as a table of players and sites, and look at the sync state, the newest records and the usage reports. The page talks to the relay directly from the browser; only the relay address is remembered, the password and the token are not stored. (#91)
- The relay holds the circle of a group of friends: sites (registered locations the admin approves), circle players, the mapping of a site's players to them and a rule per player that lists the sites that get his matches. A site puts the records of its finished matches (plain JSON in R2, `relay/migrations/0004_circle.sql`) and lists and fetches those meant for it; the admin routes (`/admin/...`, JSON only, a login with a password whose salted hash is a Worker secret written by `npm run admin-password`, a token of one hour) manage sites, players, mappings and rules and show the sync state, the newest records without their content and the usage reports. (#90)
- The last turn of an online match can be corrected, a dart of it or its total, also the turn that ended the match: the site that threw it corrects it, the relay replaces the turn and the other sites play it again (the match goes on or ends differently as it does locally). The dart chips on the result page show for the turns thrown at this site. (#87)
- Undo works in an online match: the site that threw the last turn takes it back on every site, also the turn that ended the match (the match is played on). The Undo buttons show in online matches too. (#86)
- A finished X01 or Elimination match can be turned into a record, a self-contained JSON document, and stored again from one (`breakfast/match_record.py`): its format is independent of the database tables, a `revision` of the match rises with every close, an imported match carries its origin, its players become guests unless mapped to local players, and it is never exported again. There is no button for it yet. (#85)
- The result page of a finished match, on the TV and in the Home app, lists the achievements earned in it, grouped by player; a click opens the description. The list is also in the details of a match in the Stats page. `GET /api/stats/match/{match_id}/achievements` returns it, and the game snapshots carry their `match_id`. (#83)

### Changed
- Relay protocol version 3: `undo`, `undone`, `undo_rejected`, `turn_corrected` and `resync` are new, `welcome` carries the `epoch` of the match and a rejoin sends it; sites on version 2 are asked to upgrade. (#86)
- The players of other sites in an online match are stored as guests (`name@site`) instead of ordinary players: they stay visible in the match, but have no entry in the Players tab, no place in the rankings and earn no achievements, and they never merge with a local player of the same name. (#79)
- The achievement banner during a game is about 1.5 times larger. (#83)
- Player names are stored in lower case and shown in upper case, whatever the spelling when the player was created; the voice file of a player is `<name>.mp3`, so the name on the screen and the key in the Voice Pack tab no longer differ in case. Names of an older database are changed once at the start (a copy of `stats.db` is made first, players that differ only in case are merged, a pair that played in the same match is left alone and logged), and so are the keys and voice files of the private voice-pack files. (#82)

### Fixed
- In an online match the board shows the darts of a player at another site where they landed, as they arrive, and takes them off when his turn is over. (#84)
- The automatic update crashed the update check with `'str' object has no attribute 'parent'` before it could install.

## [1.9.0] - 2026-10-22

### Added
- A player can be deleted completely (Players tab, with the number of matches and achievements named in the confirmation, a typed word and the location PIN when one is set): matches only this player played are deleted, in matches with others the player shows as "Deleted player" and keeps no dart positions, achievements are removed; a copy of `stats.db` is made first. (#67)
- A match can be deleted from the list of recent matches (with the achievements earned in it); it asks for the location PIN when one is set. (#81)
- Voice chat in online matches: a Voice chat button in the lobby and on the TV view opens a page on the relay (HTTPS, so the browser allows the microphone) where the sites talk to each other directly (WebRTC); mute, level, who is speaking and the choice of the microphone; STUN, and TURN through a Cloudflare TURN key given to the relay as secrets. (#78)
- The Online page lists the open matches of linked locations (fetched when the page opens and on Refresh); one click joins without code and password. A match of a registered location is announced to its links, a host needs no password (empty: only linked locations can join), the site name falls back to the location's name. (#77)
- Online lobby: every site says when it is ready, the host's Start waits for all sites; players taken by another site show which one, and a site name that is already taken gets a clear message. (#77)
- An installation can register as a location at the relay (Settings → Connections → Location Online Settings) with a name and a local PIN, create a one-time invitation code and link with another location by pasting its code; links are listed and can be removed, the location can be renamed and signed off again and its PIN changed; the calls are logged. The relay stores locations, invitations and links in D1 (`relay/migrations/0002_locations.sql`) and checks signed requests (Ed25519). (#76)

### Changed
- A game that is cancelled before its end is no longer stored; an unfinished match older than 7 days is deleted when the next game starts. (#81)
- Relay protocol version 2: `hello` takes a `ticket` instead of the password for a join through a link, `lobby` lists `ready` per site and `lobby_set_ready` is new; sites on version 1 are asked to upgrade. (#77)

## [1.8.0] - 2026-10-21

### Added
- The LED display (`ESPHome/esp.yaml`) shows Field Training, Black Belt, Warm-up, Checkout Training, Target Battle and Killer: the darts of the turn, the figures of the game on the six digits, the target as two small digits on the matrix with hit, miss and win animations, the dart count or the lives of a Killer on the strip. A stopped board makes the strip pulse red and shows `StoP`. (#75)
- Home Assistant entities for the games with their own topics and for Elimination: their state, an Active sensor each and Stop and Undo buttons for their command topics (`ESPHome/mqtt/`). (#75)
- New MQTT topics `field_training/darts`, `killer/current_number`, `current_lives`, `current_killer`, `alive` and `checkout_training/remaining`. (#75)
- The TV views of all games show a Start button instead of Reset while the board is stopped (camera standby time) and start it again.

### Fixed
- The LED display shows a missed dart and a change of player: the dart event was searched without the space the JSON has after the colon, so every dart counted as a hit and the arrow never showed. (#75)
- The board status of the local board connection is published to MQTT when it changes and once when the connection opens; before, it was only published together with another event. (#75)
- Resuming a match after the start opens the TV view, where the match goes on; the question is also asked when the page is open on the TV view.
- The top bar turns red when the board has stopped, also when it stopped before Breakfast started: the board status is asked once when the connection to the board opens.

## [1.7.0] - 2026-10-21

### Added
- The web UI port can be changed in Settings → Dev: in Docker the updater service checks that the port is free, stores it as `BREAKFAST_PORT` in an untracked `.env` file and recreates the container, elsewhere it is saved to the config and taken at the next restart; the page opens at the new address. (#73)

### Changed
- The settings are grouped into the tabs Appearance, Audio & Voice (sub-tabs Caller, Voice Pack, Achievements), Connections (board data source, MQTT, online play), System (updates, usage reports, statistics) and Dev (logging, web UI port, recording, demo runs); every tab and sub-tab has its own address (`#settings/audio`), the update notice opens System, the data source of the board is called board data source, Achievements no longer need the Dev tab and the Voice Pack editor lists Add / edit entry before the existing entries. (#73)
- The theme setting is gone: Ocean, Sunset and Forest are palettes next to the others (Default is the green look), a palette sets the accent color together with the aurora colors, and a `[web] theme` of an older config is read as the palette until one is chosen. The hex field of a palette color shows only while the color is changed. (#73)
- Saving settings only asks for a restart for settings that changed and need one; the notice names them, stays until it is dismissed or the app was restarted and has a Restart button. (#73)
- Settings stay available while a game runs, with a link back to the game; Apply port and the demo runs are disabled until the game is over; Restart and Install update warn whether the game is saved or lost. (#73)

### Fixed
- Saving unchanged settings no longer reports a restart as required, and the log level, the relay address, the site name, usage reports and the joke of the day no longer ask for one. (#73)

## [1.6.0] - 2026-10-20

### Added
- The summary of an X01 match can be saved as an image (overview with the legs won, the figures and the highlights): through the share dialog where the browser offers one, else as a download (#63).
- The X01 statistics show the first-9 average (the first three turns of each leg): as a ranking in Players compared and, next to the 3-dart average, in the average over time of a player (#64).
- Updates can be installed automatically (`[updates] auto_install`, Settings → Update check, off by default): a newer patch or minor release is installed after the start and at 04:00 every day, not while a game is running, a new major version is only announced, and a version that was tried before is not tried again (#72).
- The statistics database is copied to a `backups` folder next to it before every update (Docker and Windows, the last three are kept), a rollback puts the copy back, and Settings → Updates shows when the latest copy was made (#71).
- After an update the changes of the installed version are shown once in a dialog, taken from the changelog, and Settings → Updates reopens them (#66).
- A newer release is announced by itself: the app looks for one once after the start and then every 24 hours, and shows a dot on the Settings button, a chip at the top of Settings and a one-time notice that is not shown in the TV view or while a game is running and not again for a dismissed version. `[updates] check = false` or Settings → Update check turns it off (#61).
- A match of X01, a tournament, Elimination or Killer that is in play is saved after every change. After a restart or an update the Home app offers to resume or discard it, and the match goes on at the start of the turn that was in play. The Restart and Install update buttons warn when a game is running (#65).
- A summary of a finished X01 match: the legs won and the figures of all players side by side (averages, checkout %, 60+ to 180, busts) with the highest turn, highest checkout and fastest leg, every leg with the course of the remaining score and each turn next to the others, and a heatmap per player, for every player including the computer opponent; a Summary button on the TV result and in the match list of the X01 statistics (#62).

### Changed
- The X01 TV view follows the Elimination layout: the remaining score sits right of the dart boxes in a fixed width, vertically centered to them, the turn total and the checkout hint are at the right of the player name, the control buttons are larger and below the dart boxes with the spacing of the dart boxes, Cancel is a subdued button at the bottom right of the board box, the player table scrolls instead of growing and takes 70 % of the height next to the 30 % of the player card, and the game info (mode, score, rules, leg) is shown in the top bar instead of above the player card. (#70)
- The TV view uses the same top bar as the other pages (board, MQTT and Autodarts status, Settings), without the Open TV button; the game title, the board status glow and the sound button stay. The footer with the connection status and the version is gone. (#70)
- The Elimination TV view shows the dartboard in its own box on the right, like the X01 view, with the player card and the player list stacked on the left; the turn total sits right of the dart boxes in a fixed width and the target at the right of the player name, the control buttons are wide and below the dart boxes, the Hint button sits at the top right and a subdued Cancel button at the bottom right of the board box, the player card and the list share the height 30 to 70, the dart boxes show the field hit (T20) with its value below, and the player list uses a smaller font and scrolls instead of squeezing the rows. (#70)
- The live views of all games share the same player card (same height, padding, avatar and button position) and a list box below it. The Killer TV view follows the same layout: the dartboard in its own box on the right with a subdued Cancel button, the player card above the scrolling player list (30 to 70), wide Undo, Next and Reset buttons below the dart boxes, and the game rules in the top bar. (#70)
- The Target Battle TV view follows the same layout: the dartboard in its own box on the right with a subdued Cancel button, a player card with the target, the dart boxes, the round total and wide Undo, Next and Reset buttons, the scrolling player list and round table below it (30 to 70), and the round with its dots in the top bar. (#70)
- The Field Training, Black Belt, Warm-up and Checkout Training TV views follow the same layout: the dartboard in its own box on the right with a subdued Cancel button, the player card with the target, the dart boxes and wide Undo, Next, Reset and Finish buttons, and the progress and counters in the box below it. (#70)
- The result screens of all games use the same larger pill buttons with the same spacing as the live views, and the same labels (Rematch or Replay, Undo, Done); the Elimination result screen has no New game button and lists the placements with avatars like the Killer one, and the X01 result lists place and avatar for every player. (#70)
- During a freipass the Elimination TV view hides the target and shows Freipass larger in its place.
- The rematch dialog of an Elimination match has an opaque background, and the Rematch button on its result screen is the green one instead of New game.
- Confirmation questions (cancel a game, undo a turn, delete, restart, install an update, ...) and error messages use an own dialog (Yes and No, or OK) instead of the browser's. (#70)
- The MQTT status dot in the top bar and the TV footer is hidden when MQTT is not configured or switched off.

### Fixed
- The Reset button (with a board icon) is back in the X01 TV view for matches scored by Breakfast and is also in the Elimination TV view; the Next Player button is labeled Next. (#70)

## [1.5.0] - 2026-10-17

### Added
- Optional anonymous usage and error reports, off by default: Settings → Usage reports switches them on and shows what is queued and sent; the relay stores them in a D1 database after a strict check (#58).
- A computer opponent for X01 matches and tournaments: add it on the setup page with one of five stages from beginner to pro, defined by how precisely it throws at the triple 20; it throws at the triple 20, follows the checkout chart once it can finish, respects the in and out mode, and leaves no turns, results or achievements (#47).
- The correction dialog is the dartboard only: pressing it stores the spot instead of the center of the field, with a magnifier above the finger, and such a dart counts in the position statistics; the field buttons of the dialog and the Correct row of the X01 controls are gone, and the dialog has an opaque background (#59).
- Warm-up: a round over every segment of the board for one player, the big singles, the bull, the small singles, the bull, the doubles, the bull, the triples and the bull's eye in order, each field thrown at until it is hit, over all stations or only the ones that are switched on (the bull comes between them), with a setup page, a live view that lights the part of the field that is up, a result with the darts per station, the slowest fields and a comparison with earlier runs over the same stations, a card on Home and a Warm-up chip in the Stats (#33)

### Changed
- The unused translation of Cricket matches of the board software is removed; Breakfast has no Cricket mode.

### Fixed
- An empty dart box on the TV view opens the correction dialog in every X01 match, to enter a dart the board did not see (#59).
- A dart entered by hand, in Breakfast or in the board software, shows on the board view of the turn and is numbered by its place in it (#59).
- In an X01 match counted by the board software the darts and the total of a turn are cleared when the darts are pulled, not only at the next throw (#60).
- The Next button of the Black Belt and Random checkout TV views ends the turn instead of doing nothing.
- The Windows start notes and the German text of the Dev tab named the removed `/tv` page; they point to the TV view `/#tv` now

## [1.4.0] - 2026-10-15

### Added
- A small info button after the title of the X01, tournament, Elimination, Target Battle, Killer, Field Training, Black Belt and Random checkout pages shows what the game is and what its settings mean.
- Max rounds for X01 and tournaments (no limit, 15, 25 or 50): a leg that nobody has checked out after that many rounds is decided by a bull-off, the closest dart wins; such a leg counts as a leg win but stays out of the best-leg statistics (#48, #45).
- X01 tournaments: single elimination with byes, legs to win per round, a bull-off or a draw for who throws first, a bracket drawn at random with seats that can be moved by hand, the next match starting by itself after a result; the bracket is stored in `stats.db` and its matches carry the tournament (#45).
- X01 mode scored by Breakfast: start a match in Breakfast with base score, in mode and out mode (straight, double, master), legs to win and any number of players; a bull-off or a draw decides who starts; stored as a regular X01 match (#48).

### Changed
- The TV view is the route `/#tv` of the main page; the separate `/tv` page is gone.
- The cards on the Play page and the Checkout Trainer page show no description line and no arrow, only the icon and the name.
- The setup pages of X01, tournaments, Elimination, Target Battle and Killer list the options and the player choice on the left and the players on the right; every setup page can add a new player.

### Fixed
- Voice calls stay silent after a game start until the sound is toggled: the TV view is now part of the page you start the game on (`/#tv`), so the click that starts a game also unlocks the sound; a directly opened TV view shows a "Tap for sound" note (#56).

## [1.3.0] - 2026-10-14

### Added
- Players tab can merge a player into another one, for example after a name change: matches, stats and achievements move to the target, the source is removed, and a copy of `stats.db` is made first (#52).
- Side menu entry that opens the Autodarts web app in a new tab (#51).
- Next button next to Undo in Elimination, Killer, Target Battle, Field Training, Black Belt and the Checkout Trainer: ends the turn by hand like pulling the darts, a turn without a dart counts as misses (#55).
- A dart the board did not detect can be entered by hand: tap its empty dart box in Elimination, Killer, Target Battle, Field Training, Black Belt or the Checkout Trainer and pick the field (#54).
- Elimination on the TV view can mark the fields on the board that still beat the target; switched with the Hint button during a match or in the Settings, off by default (#50).
- Computer opponent for Elimination and Killer: added on the setup page with a level from 10+ to 110+ (its three-dart average), it throws its darts through the same path as the board with short pauses and waits for the board to be clear. Matches with a computer are stored and marked (`matches.has_bot`); the computer has no stats, leaderboard entries or achievements; with `[dev] enabled` a game may consist of computer players only (#35).

### Fixed
- The board in the Elimination and X01 views on the TV is shown without a board connection too (#53).
- Voice-pack generation sends fewer requests at once and retries when the speech service rejects one, instead of aborting the run.

## [1.2.0] - 2026-10-07

### Added
- Checkout Trainer on the Play page, with three exercises: Random checkout (a finishable score from 2 to 170 is drawn, up to three darts on the board, in a range, a number of attempts and optionally with the standard route shown, with the next score drawn after a miss), Route quiz (tap the first dart of a route on a virtual board) and Setup shots (tap the darts that set up a finish and see what is left and what it allows). The routes come from a table of the usual checkout chart; any other valid route counts too. The Stats page has a Checkout view with the success rate by range and score and the weakest scores (#32).

### Changed
- The Stop button of the games on `/tv` is now Cancel, as are its questions and the messages that ask to cancel a running game first; in German Abbrechen instead of Stopp.
- Achievements that can be decided during a match (a bullseye, a maximum, a first hit in Killer, ...) are announced as soon as they happen, as provisional, and made final when the match ends; only the ones that need the result (a win, a first match, the counters) come at the end. An undo takes a provisional one back, and a match that is abandoned stores nothing, so a game with many players no longer ends with minutes of banners (#44).

### Fixed
- Achievements earned together in one match are announced one at a time, each with its own banner and sound, one banner length apart; before, the sounds ran back to back while the first banner was still showing (#36).
- Elimination: a dart of the last turn can be corrected after it ended the match; the finished screens show the darts of that turn, tapping one plays the turn again with the corrected dart and resumes the match if it no longer decides it. The correction of a turn total no longer changes the turn before after such a finish (#43).
- A build from source (`npm run build` in `frontend/`) now writes the Web UI to `breakfast/web/dist`, where the server serves it from; before, it landed in `frontend/dist` and a source install showed no or an outdated interface.

## [1.1.0] - 2026-10-07

### Added
- Settings → General → Aurora and glass: speed, intensity and softness of the aurora, the tilted streaks on or off, five ready-made palettes (Northern lights, Ember, Lavender, Graphite, Sakura), the milkiness of the glass panels and how much the top bar covers the page under it, each as a slider with a live preview; and a pause that saves power: the aurora always stops while the page is hidden and, with `aurora_pause_idle`, after some minutes without input. `[web] aurora_palette`, `aurora_streaks`, `aurora_speed`, `aurora_intensity`, `aurora_blur`, `aurora_pause_idle`, `glass_strength`, `bar_opacity`.
- Aurora colors: the same section sets the base color and the three color areas of the background, each with sliders for hue, saturation and brightness (or a hex value), shown at once while picking; `[web] aurora_base`, `aurora_1`, `aurora_2`, `aurora_3`, a color you do not set stays the one of the theme.
- Setting `[web] aurora_animation` (the same section, Animate the background): false lets the aurora in the background stand still, which saves power and heat; it applies at once.
- A standalone Windows version: `breakfast-windows-vX.Y.Z.zip` with `breakfast.exe`, no Python or Docker needed, with its own data folder, a first-start setup in the web UI, an autostart script, `ffmpeg` included, and updates from Settings → Updates with a checksum check and an automatic rollback (#38).
- Windows build: `breakfast.exe` carries a version resource (product name and version) (#38).
- Voice-pack player names live in a private file `data/voicepack/<pack>.toml` that git does not track: the Voice Pack tab saves them there instead of into the plan, and the generator (`--overlay <file>`) and the tab merge them into the plan's "Player names" group (#42).

### Fixed
- Home and `/tv` now apply `[web] theme` and `accent_color` when they load; before, only `/audio` and the Settings page did.

### Changed
- Interface: the footer is gone, the version (five taps unlock the Dev tab) and the link to the About page sit in the sidebar, and the MQTT and Autodarts status sits next to the board status in the top bar; the top bar is nearly opaque, so the page that scrolls under it no longer shows through, and the sidebar and the page background cover the whole page, also in a full-page screenshot.
- Without an Autodarts account in the configuration, `direct` mode starts the web UI only instead of stopping with an error.
- Frontend build dependencies updated (devalue, postcss, source-map-js, nanoid), which closes the security alerts for them.

## [1.0.0] - 2026-10-06

### Added
- A Security section in the README and a `SECURITY.md`: Breakfast has no login and belongs on a trusted network.
- Voice Pack tab: a pack selector, so every plan file `tools/voicepack_<name>.toml` can be edited, listened to and regenerated, not only Leni; it starts on the active profile if that has a plan (#37).
- English voice pack plan `tools/voicepack_ryan.toml` (en-GB-RyanNeural) with the same keys as the Leni plan.
- Language switch: the interface is English or German, one language per installation, set under Settings → General → Language or with `[web] language`; it covers Home, `/tv` and `/audio`, and the achievement names and descriptions follow it (#24).

### Changed
- The updater fetches releases over HTTPS without a deploy key, an SSH address of `origin` works too.

### Removed
- The `voicepack` command (`--list`, `--installed`, `--install`) and the catalog of downloadable voice packs; generate a pack with `tools/generate_voicepack.py`, see VOICE_PACKS.md.

## [0.10.0] - 2026-10-06

### Added
- Black Belt: the doubles drill for one player, D1 to D20 and the bull's eye (or backwards) without a restart, with three darts of its own per field and the darts left after a hit as bonus darts; a setup page, a live view on `/tv` with the ladder, a result with the furthest field, restarts, darts and how far each attempt got, a card on Home and a Black Belt chip in the Stats with the belts, the furthest, the darts and the runs per player. A run ends with the belt or when it is finished. Started through `/api/black-belt/*` or MQTT (#31).
- Field Training: one player throws a number of darts at one field, a number or the bull (100 darts at a number and 50 at the bull by default), with a setup page, a live view on `/tv`, a result with points, hit rate, singles, doubles and triples, the points per turn and a board of every dart, a rating and a personal best for a full run, a card on Home and a Training chip in the Stats with the best, the average, the trend and the hit rate per player and field; a shorter run or one ended early is saved as practice. Started through `/api/field-training/*` or MQTT (#30).
- Black Belt achievements: Black Belt, Coloured Belts and Dead Eye (#31).
- Field Training achievements: Bull Drill, Hundred Darts, Triple Threat and Grand Tour; a run that is only practice counts for Triple Threat alone (#30).
- Settings → Achievements (shown with the Dev tab): every achievement with the sound it plays now, one or more files of the achievements folder to assign to it, a preview, an upload of new sounds, and renaming and deleting the files; the assignment is stored in `[achievements.sounds]` and applies at once (#25).

### Changed
- Interface: a sidebar with the main places, a top bar with the board connection, a button for the TV and Settings, glass panels over a slowly moving aurora background in the color of the accent preset, and a new Play page with the games and the training drills as cards; Players shows an avatar for every player, a small dartboard drawn from the name in the hue of the player's color; the profile, the Stats, Settings, About, the pages of the games, and the frame of `/tv` and `/audio` and the X01, Elimination, Target Battle, Killer, Field Training and Black Belt views are in the same style, with the avatar of the player in place of a color dot next to a name and for the darts on the board, and an avatar for every player in the ranking of Elimination, and a new logo and favicons replace the old ones; the other pages follow one by one (#34).
- Settings: Restart and Updates show only under the General tab.


## [0.9.0] - 2026-10-04

### Added
- Achievements: 91 of them for every game mode, from Bullseye to the Four-Course Meal, some with tiers and 34 secret ones. The stats database records who earned which, an undo or correction that reopens a match takes it back (#23).
- Achievements: `/tv` shows an unlock banner when a player earns one, several one after the other, and plays `achievement_<id>` or `achievement` from the `achievements/` folder of the sound directory if a file exists (#23).
- Player profile: the Players tab opens a profile with the player's achievements as badges, in sections by game mode, with the progress to the next tier and the share of players who have each (#23).
- Badge motifs for every achievement, drawn in a style per game mode; an achievement without a motif shows a star (#23).
- Target Battle game with a setup page, a live view with a wheel for the target, a result page, voice calls, a `wheel` sound if you supply one, and a Stats chip with a scoring profile filter (#21).
- Killer game, started through `/api/killer/*` or MQTT, with a setup page, a live view on `/tv` that colors the field of every number in the color of its player, a result page with a rematch and a correction of the last turn, voice calls and a Stats chip (#20).
- Killer: a bull-off for the first player and a throw for the numbers before the game, both on by default (#20).
- Every X01 and Elimination turn stores the time it was played (#27).
- Setting `[stats] timezone` (also under Settings → Statistics, which suggests the zone of the browser while none is set), an IANA name such as `Europe/Zurich`, default `UTC` (#27).
- Player profile: a color picker for the player's color, stored with the player (#29).

### Changed
- Elimination: a dart corrected by tapping is stored with its field and counts for achievements, like a corrected dart in X01 (#27).
- Elimination, Target Battle and Killer share one base for the darts of a turn, corrections and undo; nothing changes from the outside (#28).
- Home: the cards are grouped as Elimination, Target Battle, Killer and TV, then Players and Stats, then Board and Settings.

## [0.8.1] - 2026-10-03

### Changed
- Elimination: `life_lost` is played without the player's name, also when fewer than three darts were detected; `eliminated` still follows the name.

### Fixed
- Announcements are no longer cut off at the start or skipped: the `/audio` page, the TV page and the voice pack preview play through one shared audio context instead of opening a new stream per sound (#18).
- A sound that fails to load or play is reported in the audio page log and the browser console instead of being skipped silently (#18).
- Pages that connect get the current state, including the player list, instead of an older cached copy that could be empty until the next game event.
- A player added, hidden, unhidden or deleted in the Players tab updates the open pages right away.
- Freeplay: a dart outside the board no longer counts its sector number towards the turn total published over MQTT (`autodarts/freeplay/total`, `throw{1,2,3}_value`).
- Freeplay LED display: a missed dart shows `0` instead of `-`, so it can be told apart from a dart not thrown yet (#7).

## [0.8.0] - 2026-10-02

### Added
- Online Elimination: sites at different places play one match through a relay; the host sets lives and order, every site stores the whole match, the host can start a rematch from the result page, and the relay (`relay/`) is a Cloudflare Worker (#10).

### Fixed
- The X01 bust sound `ambient_noscore` no longer plays when the ambient volume is 0 (#8).
- The player is named at every change again once the checkout limit applies (#6).

### Changed
- X01: `announce_change` is on by default and follows `call_player` (#6, #8).
- X01: the winner's name is called before `gameshot` and `matchshot` (#8).
- X01: a checkout call without a `require_<n>` recording is skipped instead of stopping after "you require" (#8).
- Checkout % counts the darts thrown at a score a double can finish instead of the turns that started in checkout range, like Autodarts.
- Darts thrown at an odd score no longer count as checkout attempts.
- The Home pages scroll as a whole with header and footer pinned, so a full-page screenshot and a print capture the whole page (#17).

### Removed
- Double %: it showed the same numbers as checkout %.

## [0.7.0] - 2026-10-02

### Added
- About page behind an ℹ️ button in the footer: version, release time, joke of the day and changelog; `[web] joke_of_the_day` turns the joke off (#11).
- The position of every dart is stored for X01 and Elimination; the Stats heatmap can show where the darts landed, with a density overlay from 30 darts on, and the Elimination view gets the same board (#15).

### Fixed
- The dart that busts is stored, and a bust on the first dart no longer loses the turn (#16).

### Changed
- The release date is a UTC timestamp, the footer shows only the version (#11).

## [0.6.0] - 2026-10-02

### Added
- Stats tab, X01 view: overview, records, players compared and per-player charts, top 10 legs and checkouts (#14).
- Stats tab, Elimination view: overview and records, placements, form, head to head, game length and activity (#14).
- Stats tab: chips to switch between an X01 view and an Elimination view (#14).
- Elimination turns are stored with score, target and outcome (#14).

### Changed
- The Home pages scroll anywhere in the window and use a wider content column.
- The turn that ends an Elimination match is stored as well (#14).

### Removed
- Stats tab: the screen that mixed X01 and Elimination (#14).

## [0.5.0] - 2026-10-01

### Added
- TV view: dart boxes and the live dartboard while no match is running (#13).
- X01: tapping a dart box opens the correction dialog.
- TV view: live dart positions on a dartboard in X01 and Elimination (#12).
- Clickable dartboard for correcting a misdetected dart (#9).
- Expanded Elimination matches under Recent matches show placement, lives, turns and average (#5).
- Per-player dashboard: Elimination section with games, wins, win rate, placements and darts per turn (#1).

### Fixed
- X01 throw corrections send the field as `coords`, which Autodarts accepts instead of answering 502.

### Changed
- A rejected X01 throw correction logs the Autodarts response.

## [0.4.1] - 2026-09-30

### Fixed
- The update panel no longer reports "rolled back" while the update is still building (#3).
- The updater restarts itself through a detached helper container (#4).

## [0.4.0] - 2026-09-30

### Added
- DEBUG/INFO logging across the app; config changes log keys, never values.
- Colored log output, opt out with `NO_COLOR`; `LOG_LEVEL` sets the level, also for the updater.
- X01: "Bogey — no checkout" badge on /tv for scores without a 3-dart finish.
- Freeplay audio: a miss comment per dart and the turn total.
- The voice-pack profile setting is a dropdown of the installed profiles.
- Elimination: Undo walks back the last completed turn, also in a finished match.
- Settings: Voice Pack tab to add, preview, save and delete voice-pack entries.

### Changed
- Internal code comments and docs tidied.
- Solo X01 sessions no longer count toward wins and win/loss.

### Fixed
- Autodarts messages are processed one at a time in arrival order (#2).

## [0.3.0] - 2026-08-18

### Added
- The /tv header glows green/yellow/red with the board status.

### Fixed
- Elimination setup: the player chips and the game-players list no longer reflow each other.

## [0.2.0] - 2026-08-18

### Added
- GitHub issue templates for bug reports, feature requests, and change requests.
- Self-update: a Settings panel checks for and installs a newer release, via a new `updater` service, with rollback.

### Changed
- Dev-mode unlock needs 5 taps on the version number instead of 7.

## [0.1.0] - 2026-07-08
- Start of a clean tracked history.
