# Disney Solitaire Bot: Design Document

Status: Draft v0.1
Owner: Davel
Last updated: 2026-11-08

---

## 1. Overview

A Python program that plays Disney Solitaire on an Android emulator. It reads the screen, decides on moves, taps the screen, and progresses through levels without spending real money.

## 2. Goals and Non-Goals

### Goals
- G1: Win levels automatically, one after another, without human input.
- G2: Handle the "extras": daily rewards, free chests, level-up pop-ups, tutorial prompts, and reconnect screens.
- G3: Never trigger a purchase. This is a hard safety requirement (see 8.1).
- G4: Be debuggable. Every decision should be logged with the screenshot that caused it.
- G5: Be resumable. If the bot crashes or the game restarts, it figures out where it is and carries on.
- G6: Offer two modes that share the same vision and solver: **Advisor** (suggests the move, and you tap it yourself) and **Auto** (taps for you). See 5.8.
- G7: Offer a standalone **Collector** mode that only collects the hourly reward. See 5.9.
- G8: Make it a project piece anyone can use, mainly **Collector** and **Advisor** (added 2026-11-23). Someone new should be able to install it, point it at their own BlueStacks instance and run either mode with no code changes and no knowledge of this setup. That means a README with setup steps, the device found by setting rather than by this machine's instance names and ports, and an Advisor fast enough to keep up with a person playing (the user's worry: it is too slow for others to use). Auto mode stays a personal tool, not a feature for others.

### Non-Goals
- Bypassing or modifying the game client, memory editing, or fake purchases.
- Spoofing device or emulator fingerprints, or otherwise hiding the automation from the game.
- Running at scale or on many accounts.
- Supporting iOS.
- Beating a level every time. Some levels depend on luck, and losing a level and retrying (if the wallet allows) is acceptable.

## 3a. Confirmed Rules (from hands-on play, 2026-11-08)

This section is authoritative. Where it conflicts with the assumptions table in section 3, this section wins.

**Core play**
- The board holds cards in the layout; some are face-down underneath others and are revealed as the cards on top are removed.
- You play a board card that is **one rank above or below** the card on the waste pile.
- Ranks **wrap around in a circle**: A-K-Q-J-10-9-8-7-6-5-4-3-2-A-K. So an Ace matches both a King and a 2, and a King matches both a Queen and an Ace. The rules engine must use modular rank arithmetic.
- When there is no match, you **draw** from the face-down draw pile, or use a **wild card**.
- A wild card lets any card be played on it.

**Economy**
- Draws and wild cards cost **in-game coins** once your free ones run out.
- **Stages cost coins to enter**, and a higher multiplier costs more coins and pays more stars (1–10 stars per stage).
- Coins come from an **hourly reward equal to the base cost of one stage entry (2,300 on your main account at the moment, and it rises along with the stage cost)**, plus level completion rewards (as long as you don't quit mid-level) and streak bonuses. **Later data (3d) suggests the reward does not always equal the stage cost** (1,500 reward at level 13, 1,200 cost at level 14), so read both values rather than assuming they match.
- **Free tickets** are a second currency, earned by finishing levels. A ticket gives free entry to one stage, or lowers the coin cost of a multiplied stage.

**Streak bonus**
- The streak counter goes up by one each time you remove a board card **without drawing a new card**, so a draw ends the streak. The streak has a **target length that is random per streak, from 4 to 8 (possibly up to 10; 8 is the highest seen)**. The target is shown as a row of blank dots in the top-right streak tracker, and one dot fills in blue for each board card removed. The streak ends when the row is full (success, and the reward in the blue banner is awarded) or when a draw happens (failure, and the dots empty). Rewards are coins, extra draws, or wild cards added to the draw pile.

**Progression**
- **Levels** increase with play. **Scenes** advance by spending the **stars** earned from completed stages, and scene progression is the main goal of the game.

**Stage types seen so far (2, at scene 7)**
1. **Static stage:** a fixed board with the top cards exposed and the cards underneath revealed as they are removed.
2. **Red carpet stage:** cards sit on a carpet that is rolled up at the right edge. **It is not timed.** The carpet only advances when you remove cards on the left, which reveals more cards on the right. Cards under the roll are hidden until then.

**Special random cards** (each can become one of three things)
- **Bonus card:** adds cards to the draw pile.
- **Wild card:** goes into the draw pile.
- **Shifting card (the game calls it a Runner Card):** its rank moves up or down by one with each move you make, and its chevrons show which way (see 3e).
- The **random card** is a green card with a gold "?" on the board. It is a board card (not a draw). **It resolves into one of the three things above once it is the top card, meaning nothing (no card and no portrait) covers it.** Until then it stays a "?".

**Puzzle portraits**
- A framed portrait (purple frame with jigsaw pieces, for example a Disney character) sits over part of the board and blocks the cards behind it.
- The portrait has **lines marking the slots where the pieces go, so the number of slots tells you how many pieces are needed**.
- Normally **2–4 cards hold puzzle pieces**. Remove those cards and the portrait completes, then it disappears and reveals the cards under it.
- **Piece cards are recognizable before they are revealed:** they are **jigsaw-shaped orange or yellow tiles** (see 3e) rather than blue card backs, and the edge of one often peeks out from behind a face-up card (your arrows show one to the right of the 6♥ and one under the 4♣). The vision step can therefore find them by colour, even while they are partly covered.
- Until it completes, the portrait acts as an obstacle. The cards under it are unknown and cannot be played.

### What this changes in the design
- **Coins are a resource the solver must manage.** Every paid draw has a cost, so the solver's objective is no longer just "win" but "win while spending as few coins as possible, and keep a coin balance that can pay for the next stage". Add a `wallet` to `GameState`, and a coin-aware term to the heuristic.
- **Stage selection is a decision.** Choose the multiplier by balancing cost against stars earned, and by coin income per hour. The orchestrator needs a simple economy policy (see section 5.7).
- **The bot must idle.** If the wallet cannot pay for a stage, it waits for the hourly reward instead of burning coins on losing attempts.
- **Streaks matter.** The solver should favour move orders that chain board plays with no draw in between, because the counter resets on a draw and the rewards pay for future draws. Drawing early, before the board has runs to play, is cheapest for the streak when it has to happen. The streak target is visible on screen, so the solver can read how many dots are filled and how many remain. A bought wild does not reset the streak, so when the bot is stuck mid-streak and the wallet allows it, buying a wild keeps the streak alive where a draw would end it. The solver should weigh the wild's coin price against the streak reward at stake.
- **Shifting cards break static assumptions.** A shifting card's rank changes after every move, in the direction its chevrons show, so the model needs to track its rank and direction and the solver must simulate the shift when looking ahead.
- **Red carpet stages need their own solver mode.** There is no time pressure, but only part of the stage is visible. The solver should treat cards under the roll as unknown, and value moves that clear the left side because they reveal more of the stage.
- **Perception needs more templates:** shifting cards, bonus cards, random (green ?) cards, puzzle portraits and puzzle-piece cards, carpet UI, coin counter, wallet balance, and the draw-pile counter.
- **Random cards resolve when uncovered.** A covered "?" is unknown, so the solver should treat it as a card that may become a bonus (more draws), a wild, or a shifting card once it is exposed, and can value uncovering it as a chance at one of the three outcomes.
- **Puzzle portraits are a solver objective.** The cards that hold the pieces must be cleared to unlock the board behind the portrait, so the solver should value plays that clear piece cards (found by their orange or yellow jigsaw tile) and treat everything under the portrait as unknown until it completes.
- **Wrap-around adjacency** is simple in code: `(a - b) % 13 in (1, 12)`.

## 3. Assumptions to Verify (original, partly superseded by 3a)

These came from my understanding of the game before hands-on play. Most are now answered in 3a.

| # | Assumption | How to verify |
|---|-----------|---------------|
| A1 | Gameplay is TriPeaks-style: play a board card that is one rank higher or lower than the waste-pile card, or draw from the stock. | Play 5 levels and note the rules. |
| A2 | Some board cards start face-down and are revealed when the cards covering them are cleared. | Same. |
| A3 | Stock contents are hidden until drawn, so the solver has partial information. | Same. |
| A4 | Wild cards and special cards exist, and their rules vary by level. | Catalogue them while playing. |
| A5 | Boosters can be earned for free (rewards, chests), and some cost coins or real money. | Inspect the booster UI. |
| A6 | The layout and card art are consistent at a fixed emulator resolution. | Take screenshots at a fixed resolution and compare. |

## 3b. Screen Catalogue (from your screenshots, 2026-11-08)

All screenshots are **2340×1080, landscape**. Configure the emulator to the same aspect ratio, or store tap targets as fractions of the screen size so they scale.

### Board HUD (present on every board screen)
- **Top left:** settings gear, coin balance with an "APPLIED" coupon tag.
- **Top right:** the STREAK BONUS tracker, a row of dots whose count is the streak target (4–8 seen, random per streak), with a blue banner showing the reward for completing it (coins, +1 draw, or wild). Read both the number of dots and how many are filled blue.
- **Bottom:** draw pile (stacked card edges, so the count can be estimated from the edges), the waste card, a green **undo** button with a coin price, and a **wild** button at the bottom right with a coin price. A red **END LEVEL** button sits at the bottom left, but **only once the draw pile is empty** (seen on BlueStacks, 2026-11-08), so it also signals that the free draws are gone. While draws remain, Tinker Bell and a chest are there without the button. Undo is absent at the start of a level and appears after the first move (see 3d).
- **Empty draw pile:** the draw-pile position has two states, a stack of card edges or a "+N" badge with a coin price (seen: +6 for 15,500, +5 for 4,600 and +5 for 300). Undo was seen at 60, 600, 900 and 3,100, and wild at 500, 5,800 and 19,500. Prices differ between screenshots, probably by level or multiplier, so read them each time rather than hardcoding.

### Board looks seen
1. **Small pyramid** (static): a few cards stacked in a pyramid.
2. **Arch / fan** (static, higher level): two curved wings plus a centre pyramid. **Many cards are tilted**, so card matching must cope with rotation (de-rotate before reading, or use rotation-tolerant matching).
3. **Red carpet:** overlapping cards in columns across the carpet, with a roll at the right edge and arrows on the left.

Other details:
- **Card back:** blue with a Mickey emblem. **Wild:** gold card with a wizard hat and "WILD", which can also sit on the waste pile.
- **Bonus card:** purple with a gold border and a number (+2 to +5 seen) showing how many cards it adds to the draw pile. Read the number rather than matching one fixed template.
- **Animation:** played cards fly to the waste pile at an angle. Wait for the screen to be stable (two near-identical frames) before reading.
- The **random card** (green with a gold "?") is captured in English in 3e. The web screenshots used earlier were in German (the streak label read "SERIENBONUS"). **Use icons, colours and shapes for recognition, never text**, and capture the real templates from your own English-language screenshots.

### Other screens
- **Stage select ("Level 181" and "Level 184"):** −/+ multiplier buttons, PLAY, a red X, and a cost line. At level 184 with no ticket the tiers cost **2,300 / 4,600 / 9,200 coins**, a 1:2:4 ratio, with a fourth tier locked. Coin rewards scale the same way (the "x2 coins" and "x4 coins" tags), and so do the event items, which differ by level (poison apples, fire and puzzle pieces at 181; lamps, tridents and brooms at 184). The star count equals the tier (1, 2, 3).
  - **Free ticket:** a reward for finishing levels. Comparing the two levels, a ticket takes off exactly one base cost (2,300): the tier-1 cost becomes free, tier 2 shows 2,300 instead of 4,600, and tier 3 shows 6,900 instead of 9,200. That is inferred from the numbers, so confirm it next time you have a ticket.
- **Home screen (seen at level 13, BlueStacks):** coin balance top left, star total top right, a scene button with progress at the bottom left (Scene 1, 1/6), and a green LEVEL button at the bottom right. The bottom centre shows the hourly reward state: a purple **COLLECT** button with the amount when it is ready (1,500 at level 13), or a **Next Bonus** countdown (mm:ss, starting from about 60:00 after collecting). The bot can read this countdown to schedule its wait. Tapping COLLECT added exactly the amount shown (13,380 to 14,880). See 3d for how this compares with the stage cost.
- **Scene progress (Bonus Scene 2):** a progress bar (4/7) and a list of characters (Maui, HeiHei) that each cost 7 stars to unlock. Your star total is shown top right (6).
- **Win ("YOU DID IT!"):** "tap anywhere to collect". Rewards seen: 2,645 coins, ×10 poison apples, ×1 fire, ×1 puzzle piece, plus the star.
- **End-level confirm ("ARE YOU SURE?", then the event at risk, such as "Your fire will reset!"):** red **GIVE UP** and green **PLAY** buttons. The bot must always choose PLAY here.
- **Store-style pop-ups** (all have a red X at the top right and a ~15-minute countdown): Tropical Offer ($26.99 each, Buy All $29.99), Enchanted Path ($2.99, with a "Free" step and a $4.99 step behind it), 1+6 Deal ($24.99), Puzzle Deal ($19.99), and Invite Friends (an INVITE button). **Three triggers are known: tapping something you cannot afford in coins (draw, wild or undo), tapping something you cannot afford in event items (a puzzle unlock without enough pieces opened Puzzle Path), and no tap at all (Rainbow Chase and a $26.99 Enchanted Offer opened by themselves on the way home after giving up, with what set them off unknown).** Running out of draws does not trigger them, since extra draws simply cost coins.

### Findings that change the safety design
- **Most "Free" items in the offers are locked behind a paid item.** A first Free step on Puzzle Path did look claimable, but free and paid buttons sit side by side on these screens, so the bot never taps inside an offer, even on a Free button.
- **Rule 1:** any screen with a price (a "$" followed by digits, or a green price button) is classified as a store. The only allowed action is tapping the red X (or pressing back).
- **Rule 2:** END LEVEL and GIVE UP are tapped only by the deliberate stuck-state exit (see 5.5 and the rule below). In every other situation never tap them, and on the confirm dialog tap PLAY.
- **Rule 3:** never tap INVITE, the FOLLOW, SUBSCRIBE or GO NOW! buttons on "JOIN US!" popups, or anything that opens a share sheet or leaves the game. Only the red X is allowed on those screens.
- **Rule 4:** coin-priced buttons (undo, +N draws, wild) are tapped only when the economy policy in 5.7 allows it. Undo is never used.
- **Rule 5 (affordability):** before tapping anything with a cost in any currency, read its price and the balance, and tap only if the balance covers it. This is a spending rule. It reduces offers but does not prevent them, because some open with no tap.
- **Rule 6 (classify before every tap):** offers can appear at any time, on any screen transition. A tap goes ahead only if a screenshot taken immediately before it still shows the expected screen. Each known screen has a short list of permitted buttons, and any screen with a "$" price or that is unrecognised permits only the red X or back. When an offer appears, tap the X, log the screenshot, and tap nothing inside it. The classifier's tests must include every offer screen captured so far.
- **Rule 7 (home screen):** the bot taps only COLLECT, the level button and PLAY there, and never the event or offer icons.
- **Scene tasks (added 2026-11-11, from you):** the game will not go on until the scene moves, so the scene's task popup ("SCENE PROGRESS") also allows its green star-cost task buttons. Stars are earned by playing, never bought. A task is tapped only when its star cost and the balance both read and the balance covers it. Its close X stays allowed, and VIEW / All Scenes is never tapped.
- **Rule 8 (device allowlist):** `tap()` works only on the throwaway instance. The main account is record-only, with one narrow exception: Collector mode (5.9) may tap the COLLECT button there, and nothing else.
- **When the wallet can't cover any option:** the bot stops tapping priced buttons and checks whether any board move is left. If none is, the level is lost and the only way out is the **exit path**: tap END LEVEL, then GIVE UP on the confirm dialog (this is the only allowed use of those buttons). Giving up resets the fire meter, as the dialog warns. The bot then waits for the hourly reward.

## 3c. BlueStacks Findings (2026-11-08)

Screenshots from a fresh account on **BlueStacks 5 (5.22)** show the game running normally, including the tutorial ("Match cards in a row to win a Streak Bonus", with a pointing hand over PLAY).

- **Window size:** the screenshots are about 1745×934 and include BlueStacks' own toolbar (top), tool strip (right edge) and an advertising column (left edge). **Those ads belong to BlueStacks, not the game.** Capture the game area only (for example through ADB `screencap`, which returns just the Android screen) or crop the window to the game region.
- **Different aspect ratio:** the BlueStacks game area is roughly 16:9, while your phone is 19.5:9 (2340×1080). The HUD and board are positioned slightly differently, and there is no "COUPON" tag on the coin counter in BlueStacks. **Capture the vision templates from BlueStacks itself and use one fixed BlueStacks resolution.** Phone screenshots are still useful as extra training data, but templates from them will not match exactly.
- **Tutorial levels are different:** levels 1–3 are guided and can't be lost, so use a level 4 or higher for real testing. Stage cost at level 4 was 1,000 coins (it rises with level), and the stage-select popup there has no multiplier buttons yet.
- **Overlays to expect on a new account:** tutorial speech bubbles and a pointing hand. The orchestrator needs a "tutorial overlay" screen class that taps through them. A new account is also a good throwaway test account.

## 3d. Recorded Session Findings (BlueStacks, levels 13–21, 2026-11-08)

From `runs/20261108-185140/` (372 frames, levels 13–20 cleared with no loss). Where this conflicts with earlier sections, this section wins.

- **Board layouts vary by level.** Almost every level had a different arrangement, so card positions cannot be hardcoded (see 5.2).
- **Stage cost:** 1,200 on every popup captured for levels 14–20, with only PLAY and the cost shown (no multiplier buttons yet). Level 13's cost was not captured.
- **Hourly reward vs stage cost:** the reward was 1,500 at level 13 while level 14 cost 1,200, so the reward does not appear to equal the stage cost on this account.
- **The next draw can be visible.** A wild on top of the draw pile is shown face-up (frame 162), so the solver can see it coming.
- **Prices:** wild was 500 at level 13, 800 at levels 14–19 and 1,200 at levels 20–21. Undo was seen at 50, 80, 100 and 150, and it can rise within a level. +N draws cost 300 for +5 at level 13, then 600 for +5 and +6 on later levels.
- **Free boosters:** red number badges on the undo and wild buttons look like free uses. Undo shows a coin price once its badge is gone. To confirm.
- **Bonus cards** seen: +2, +3, +4 and +5.
- **Undo** is absent at the start of a level and appears after the first move.
- **Win payouts at the 1,200 cost:** 1,447, 1,390, 1,539 and 1,354, about +13–28% net if the entry is fully refunded. Level 13 paid 1,110.
- **Screens to add to the classifier:** Daily Gifts calendar (tap to collect, red X), "Your Rewards" chest, "Puzzle Collection, reach level 40" popup, red curtain transition, empty table and card deal at level start, level-select popup, and the event bar on the home screen (from level 20).
- **Animation overlaps:** cards in flight, their shadows and floating "+N" coin text overlap the board for a moment, so reads need a settled frame.
- **Not yet captured at the time:** see 3e for the Runner Card, puzzle portrait and red carpet. The green "?" card was captured later, also in 3e.

## 3e. Later Session Findings (2026-11-08 and 2026-11-09)

Throwaway account on instance `Pie64` (port 5555): `runs/20261108-191405/` (levels 25–31), `runs/20261108-194331/` (40–51), `runs/20261108-201021/` (52–54). Main account on instance `Pie64_1` (port 5565, "BlueStacks App Player 1", set `DSBOT_ADB_SERIAL=127.0.0.1:5565`): `runs/20261109-003436/` (185–187), `runs/20261109-005034/` (188–192) and `runs/20261109-023040/` (200–207). Where this conflicts with earlier sections, this section wins. Both instances are 1600×900 at 240 dpi.

**Runner Cards** (the game's name for the shifting card; first seen at level 50, introduced by a "NEW CARD!" popup)
- A normal face with pale chevrons behind the rank. **Chevrons pointing up mean the rank rises and chevrons pointing down mean it falls**. Both kinds can be on one board (level 186).
- The rank changes by one per move, and draws count as moves. It wraps around the rank circle (Q, then A, then 2 in consecutive frames on an up runner), and the suit stays the same.
- Between ranks the card briefly shows a **blank face with only chevrons**. That frame must be treated as not settled, never read as a card.

**Puzzle portraits** (common from level 25)
- Piece cards are **jigsaw-shaped orange or yellow tiles**, often poking out from under a face-up card.
- A board can have **two portraits**, each seen with 2 slots. The tiles were two colours on a two-portrait board, probably one per portrait (to confirm).
- A portrait fills in piece by piece, so progress can be read from the screen, and it disappears on completion to reveal the cards under it. A "NEW ITEM!" popup introduces them.

**Red carpet** (seen at levels 185 and 188)
- The carpet has yellow arrows on the left and a roll on the right. It advances as cards are cleared and new columns come out of the roll. It has fully unrolled when a gold tassel end shows.
- Some cards stand on blue backs, so columns hide cards too.
- A tilted +N bonus card can sit underneath two face-up cards and stays until both are gone.

**Draw pile and board**
- A wild inside the draw pile shows as a **yellow edge in the stack**, so the solver can count how many draws away it is.
- A wild can also be buried in a board stack, with its gold "WILD" visible (level 49).
- Bonus cards from +1 to +5 have been seen, and a board can open with about nine of them (level 191).

**Economy (main account, levels 188–192)**
- The session started at 27,932 coins and ended at 3,546. Purchases totalled **33,900**: three wilds on level 188 and one on 190 at 5,800 each, draw bundles on 188 and 191 at 4,600 each, and two undos on 189 (600 and 900). Level 188 alone cost 22,000 in purchases.
- Wins paid 2,570, 2,717, 2,757 and 2,670 against a 2,300 entry, a net gain of about 270–460. **One 5,800 wild costs the profit from roughly 15 wins.** See 8.6.
- **Undo's price rises each time it is used** in a level (600, 900, then 1,200 shown).
- The hourly reward was 2,300 and the stage cost was 2,300 on this account, so they matched. On the throwaway account they did not (1,500 reward vs 1,200 cost around level 14, and 1,800 vs 1,500 at level 42). Always read both.
- Multiplier buttons are present at level 185 and up. They were absent through level 54 on the throwaway account.
- Red number badges on the undo and wild buttons are free uses: they count down and a coin price returns when they run out. A level popup can show "FREE, 1 left" instead of a cost when a free ticket applies.
- Spending 7 stars unlocks a scene character, and star totals drop accordingly.

**Giving up**
- Nothing is refunded. The stage popup then says **TRY AGAIN** instead of PLAY, at the same cost.
- The confirm dialog names whichever event is at risk ("Your fire will reset", "Your rainbow WILL RESET"), so it must be recognised by its layout and buttons, not its wording.
- The Rainbow Chase event rewards winning without failing, so giving up has an extra cost during it.

**Screens to add to the classifier:** "NEW CARD!" and "NEW ITEM!" popups, scene task list, "SCENE COMPLETE!", Memory Lane scene map, Halloween Puzzle, Halloween Road, Rainbow Chase, Your Rewards, Set Complete, card-collection reward, and the "JOIN US!" popups (Facebook/Instagram/Messenger and WhatsApp). The home screen background changes with the scene, and later accounts show many more event icons, so home-screen recognition must rely on the fixed buttons.

**Real-money offers seen:** Puzzle Path ($2.99, $4.99), 1 Plus 15 ($34.99), Enchanted Offer ($26.99), Hot & Hotter ($19.99), Halloween Road ($9.99 steps). See the safety findings in 3b.

**Random "?" card** (`runs/20261109-023040/`, main account, level 207, frames 428–444)
- A green card with a gold "?", matching the web screenshots. Three appeared on one board.
- Each stayed a "?" until every card on top of it had gone, which supports the rule in 3a.
- Two outcomes were seen: a **+2 bonus card** (frames 431–433) and, inferred from timing, a **wild added to the draw pile** (the card spun at frame 442 and a yellow wild edge was in the pile by frame 444). The third outcome, a Runner Card, has not been seen, so the solver's odds start as a guess.

**Puzzle Twister event** (seen at levels 200–207): some cards carry small pink puzzle pieces and small tokens, collected when the card is removed, and 20 pieces buys a prize-wheel spin. The solver can ignore them, but the card reader must not mistake them for part of a card.

**Economy (main account, levels 200–207):** all eight levels were won, paying 2,456–2,808 on the 2,300 entry. Several appear to have been finished with a bought 5,800 wild (not totalled).

**More screens to add to the classifier:** Puzzle Twister, card-pack reveal, the large jigsaw event screen, and the Woody bedroom home scene.

**Device notes:** an Android-side "Update Google Play services" banner can appear over the game, and App Player 1 crashed once mid-level (ADB timed out and then reported the device as not found). The recorder does not reconnect after a crash. The cause of the crash is unknown.

## 4. System Architecture

```
┌────────────┐   screenshot   ┌────────────┐   GameState   ┌────────────┐
│  Emulator  │ ─────────────▶ │ Perception │ ────────────▶ │   Solver   │
│ (Android)  │                │  (OpenCV)  │               │            │
└─────▲──────┘                └────────────┘               └─────┬──────┘
      │                                                          │ Move
      │ tap / swipe          ┌────────────┐                      │
      └───────────────────── │ Controller │ ◀────────────────────┘
                             │   (ADB)    │
                             └────────────┘
         ▲                         ▲
         │      ┌─────────────┐    │
         └───── │ Orchestrator│ ───┘   (screen classifier + state machine,
                │ (main loop) │         logging, safety guard)
                └─────────────┘
```

### Modules
| Module | Responsibility |
|--------|---------------|
| `device/` | ADB wrapper: screenshot, tap, swipe, app launch and restart. |
| `vision/` | Screen classification, card detection, button detection. |
| `game/` | `GameState`, `Card`, rules, and legal-move generation. |
| `solver/` | Chooses the next move from a `GameState`. |
| `orchestrator/` | State machine across screens (menu, level, win, lose, pop-up). |
| `safety/` | Allowlist and blocklist for taps. Blocks anything that looks like a store screen. |
| `tools/` | Screenshot recorder, template-capture helper, replay viewer. |

## 5. Component Design

### 5.1 Device layer
- **Emulator:** an Android emulator on PC (Android Studio AVD, or BlueStacks or LDPlayer if the game refuses to run on the AVD). Fix the resolution and DPI (for example 1080x1920 at 420 dpi) so coordinates never change.
- **Screenshots:** `adb exec-out screencap -p`, estimated at 100–300 ms per frame but measured at about 0.9–1.5 s on BlueStacks through WSL (1600×900). `scrcpy` is a faster option if we need it later.
- **Input:** `adb shell input tap x y`. Add a small random delay and a few pixels of jitter so the taps look less mechanical (see 8.2).
- **Interface:** a small `Device` class (`screenshot() -> np.ndarray`, `tap(x, y)`, `swipe(...)`, `restart_app()`), so we can swap in a fake device for tests.

### 5.2 Perception (how the bot "sees")
The design uses three layers, simplest first:

1. **Screen classifier.** Identifies which screen we are on (level board, win screen, lose screen, daily reward, store, unknown pop-up) by matching small anchor regions against saved templates.
2. **Board reader.** Layouts differ from level to level (see 3d), so card positions cannot be hardcoded. First find every card on the table (white faces, blue backs and special cards, by colour and shape), measure each card's rotation and de-rotate it, then identify it by comparing its rank and suit corner to a template library. Overlaps between cards give the `covered_by` relationships. The HUD elements (coins, streak, draw pile, waste, undo, wild) do stay in fixed positions.
   - Face-down cards are detected by matching the card back.
   - Special cards (wilds and so on) get their own templates.
3. **Fallback.** If template matching proves brittle (animations, lighting effects, seasonal card skins), upgrade to a small CNN trained on screenshots collected by `tools/recorder`.

Implemented as of 2026-11-09: see section 13 for the code and measured results.

Recommendation: start with template matching with OpenCV (`cv2.matchTemplate`), and measure accuracy on a recorded dataset before deciding if an ML model is needed. Target: at least 99.5% correct card reads, since one misread card can cost a level.

**Verification loop:** after every tap, take a new screenshot and confirm the state changed as expected. Never assume a tap worked.

### 5.3 Game model
```python
@dataclass
class Card:
    rank: int | None        # 1-13, None if unknown
    suit: str | None
    face_up: bool
    covered_by: list[int]   # indices of cards on top of it
    kind: str               # "normal", "wild", "runner", ...
    runner_step: int = 0    # +1 or -1 for a runner, from its chevrons

@dataclass
class GameState:
    board: list[Card]
    waste_top: Card
    stock_remaining: int
    stock_top: Card | None  # next draw, when shown face-up (e.g. a wild)
    boosters: dict[str, int]
    # No move limit exists, and the goal is always to clear the board.
```
`legal_moves(state)` returns every board card that is adjacent in rank to the waste card (with the wraparound rule if the game uses one), plus "draw from stock".

### 5.4 Solver
The game is a **partial-information** problem because face-down cards and the stock are hidden. Plan, in order of complexity:

1. **V1: Greedy heuristic.** Score each legal move by how many face-down cards it uncovers, how long a chain of plays it opens up, and whether it keeps useful cards on the board. Pick the highest.
2. **V2: Lookahead search.** Search 3–6 plies deep over the *visible* state and score the leaves with the V1 heuristic. Prefer moves that keep future runs available.
3. **V3: Expectimax or Monte Carlo.** Sample the unknown cards from the remaining deck (known deck minus everything seen) and play out many random rollouts to estimate each move's win chance.

The level goal is always to clear every card from the board, and there is no move limit. The only budget is coins, so the heuristic's real tradeoff is between clearing the board and the coin cost of draws and wilds.

**Booster policy:** use only free, already-owned boosters, and only when the solver's estimated win chance is low or the level is nearly lost. Never use a booster that needs a purchase.

**Stuck-position decision: wild vs. more draws.** When no board card matches the waste card, the solver compares three options on expected coin cost, not on price alone:
1. **Buy a wild.** It costs a fixed price and **guarantees** that the next board card can be played, and it does not break the streak. It does not clear the board by itself, but it turns the stuck position into a move.
2. **Draw a card** (free draws first, then paid). A draw is a gamble: the new waste card helps only if its rank is within one (with wrap-around) of a playable board card. It resets the streak.
3. **Buy more draws** (the "+N" button). A bundle gives N chances, but each draw has only the odds in option 2, and **a bundle can be spent without removing a single card**.

How the solver estimates this:
- **Odds of a useful draw:** count the ranks that would unlock a play (the neighbours of each exposed board card), then divide by the cards still unseen, which is the known deck minus every card already seen. Hidden board cards and the draw pile share the same unseen pool, so this is only an estimate.
- **Expected cost of drawing:** price per draw divided by the chance each draw helps, plus the chance of coming up empty after the whole bundle. Compare this against the fixed wild price.
- **Endgame rule of thumb:** when only one or two cards are left on the board, a wild is usually the better buy, because it guarantees the finish while a bundle of draws can fail completely. With many cards left, free or cheap draws are usually better, since each draw only needs to unlock a run.
- **Streak value:** a draw also resets the streak, and a bought wild does not. The solver adds the streak reward at stake (dots left and the banner reward) to the wild's side of the comparison.
- **Wallet limit:** the reserve rule in 5.7 still applies, so the solver never buys either option if it would drop the wallet below one base entry cost, unless it has decided to give up on the level.


### 5.5 Orchestrator
A state machine that runs forever:

```
LAUNCH → IDENTIFY_SCREEN
  ├─ level_board  → observe → solve → act → verify → (repeat)
  ├─ win_screen   → claim reward → next level
  ├─ stuck        → no legal board move, no free draw, wallet below the cheapest option → exit path: END LEVEL → GIVE UP, then wait for the hourly reward
  ├─ daily_reward → claim (free only)
  ├─ popup        → dismiss using the close-button template
  ├─ store/offer  → SAFETY: press back, never tap inside
  └─ unknown      → save screenshot, press back, and after N repeats alert the human
```

The screen is classified again immediately before every tap (Rule 6 in 3b), because offers can open without warning.

There are no lives. The limit on play is the coin balance, so when the wallet can't cover a stage entry, the bot sleeps until the hourly reward arrives instead of buying coins.

### 5.7 Economy policy
- **Track** the coin balance (OCR or digit templates on the coin counter), free draws, and free wilds.
- **Spend order** when stuck: free draw, then free wild, then paid draw, then paid wild. Never spend if the balance after spending would be below the entry cost of the next stage, unless the level would otherwise be lost.
- **Stage choice:** default to the lowest multiplier at first, then raise it once the measured win rate and coin income support it.
- **Tickets:** track the ticket count (read it from the stage-select screen). Use a ticket for free entry at the lowest tier when the coin balance is low, and use one to cut the cost of a multiplied stage when the balance can afford the discounted price. Never skip a stage just to save a ticket if the wallet is healthy, since tickets are earned by playing.
- **Waiting:** when the balance is too low, read the Next Bonus countdown on the home screen, sleep until it ends, and then tap COLLECT.
- **Reserve rule:** keep at least one base entry cost (read from the stage popup) in the wallet after any in-level spending. That way the bot can always afford the next tier-1 entry, and it never has to wait on a loss it could have avoided.
- **Tier rule:** tiers cost 1×, 2× and 4× the base and pay 1×, 2× and 4× the coin reward, so a higher tier is only better if the bot's win rate stays high enough. Start at tier 1 and log net coins per run (reward minus entry minus draws and wilds bought) before moving up.
- **Hard rule:** only in-game coins are ever spent. Real-money purchases are blocked (see 8.1).

### 5.6 Free extras (G2)
- Daily login rewards, free chests, and timer-based collections.
- Ads: the game has none, only purchase offers, and every offer has an X in the corner. No ad handling is needed.
- Tutorial and pop-up dismissal through a library of close-button and "OK" templates.

### 5.8 Operating modes
Both modes share `vision/`, `game/`, `solver/` and `safety/`. Only the last step differs, behind a `Controller` interface.

| | Advisor (solver) | Auto |
|---|---|---|
| Who taps | You | The program, through ADB |
| Output | The suggested move, shown as an annotated screenshot or a short text line ("play 8♥, then draw") | Taps |
| Needs an emulator? | No. It can read your real phone through a `scrcpy` mirror or ADB screenshots. | Yes, or a phone with ADB input enabled |
| Detection risk | Lowest: nothing is automated | Higher, even with pacing |
| Handles pop-ups and rewards | No, you do that | Yes, via the orchestrator |

**Recommendation:** build Advisor first. It needs about 80% of the work (reading the board, the rules, the solver), it can be tested on your phone right away, and it settles the emulator question for the vision work. Auto mode is then a thin layer on top: the ADB controller, the orchestrator and the pacing rules. You can decide later whether you want it.

**Auto pacing rules:** think time drawn from a distribution (for example 0.8–3 s per move, longer when many moves are available), a small tap offset inside the card bounds, occasional short idle pauses, and a daily play cap.

### 5.9 Collector mode
A standalone third mode that collects the hourly reward while you are away. It needs none of the card reading, solver or orchestrator, so it can be built before them. **Built 2026-11-11** (`src/dsbot/collector.py`, `tools/collector.py`; see 13).

**Behaviour**
- Check the screen about once a minute. When the purple COLLECT button is showing at the bottom centre of the home screen (centre measured at (805, 813) at 1600×900 on both accounts; `HomeHud.collect_at` gives it per frame), wait a varied delay of about 1–5 minutes, then tap it.
- Each delay pushes the next timer back, so a 15-hour run yields roughly 13–14 collects rather than 15 (about 30,000–32,000 coins at a 2,300 reward).
- Run for a set duration (default 15 hours), then stop. Log every collect with a screenshot, along with the coin balance before and after when it is visible.

**Limits (this mode's only permitted input)**
- It taps one point only, and only after two fresh screenshots both match the COLLECT template. It has no other tap targets.
- It never closes popups, navigates, opens the game or restarts anything. If an offer or anything else covers the button, it does nothing and logs a screenshot. A popup can cost collects but cannot cost money.
- It stops if the instance disappears (see the crash note in 3e).

**Setup:** leave the game on the home screen with BlueStacks open, and keep the PC from sleeping.

**Risk:** this is automated input, including on the main account, and the game's terms may prohibit it. Varied timing makes it less mechanical but is no guarantee against being flagged (see 8.2). Test it on the throwaway account first.

## 6. Data and Logging
- `runs/<timestamp>/` containing every screenshot, the parsed `GameState` (JSON), the chosen move, and the result.
- A level-history file with win or lose, number of moves, and booster use. It feeds solver tuning.
- A replay tool that steps through a run frame by frame to debug misreads.

## 7. Testing Strategy
| Layer | Test |
|-------|------|
| Vision | Golden set of 100+ labelled screenshots, with a unit test asserting card reads match labels. |
| Game rules | Pure-Python unit tests for `legal_moves`. |
| Solver | A built-in **simulator** (random deals, same rules) to measure win rate without touching the emulator. |
| Orchestrator | A `FakeDevice` that replays recorded screenshot sequences. |
| Safety | Tests that the blocklist rejects taps on any store-screen region. |
| End to end | A supervised run on a real emulator, 20 levels, with a human watching. |

## 8. Risks

### 8.1 Accidental spending (highest priority)
- The emulator should have **no payment method** on the Google account, which is the strongest defence.
- Disable in-app purchases or require authentication on every purchase in the Play Store settings.
- The safety module blocks taps on any screen the classifier identifies as a store, and treats unknown screens as "press back".

### 8.2 Terms of service and account bans
Most mobile games prohibit bots and automation in their terms, and bans are possible. **No design can guarantee the bot won't be detected**, and this one doesn't try to defeat detection (no fingerprint spoofing, no hiding the emulator or ADB). What it does do:
- **Advisor mode is the lowest-risk option.** The program only reads the screen and you make every tap yourself, so there is no automated input to detect.
- **Auto mode paces itself like a person would:** variable think time before each move, longer pauses on harder boards, breaks between sessions, and no 24/7 running. This lowers the chance of being flagged, but it is not a guarantee.
- Use a secondary or throwaway account rather than your main one, and never touch the game's network traffic or files. The main account on App Player 1 is used for recording only, with you making every tap, apart from the COLLECT tap in Collector mode if you choose to run it there (Rule 8 in 3b and 5.9).
Accepting the remaining risk is your decision.

### 8.3 UI changes
Game updates, events, and seasonal skins will break templates. Mitigations: the unknown-screen handler, an easy template-capture tool, and pinning the game version (turn off auto-updates) while developing.

### 8.4 Hidden information and luck
Some levels may be unwinnable without boosters. Accept a target win rate rather than 100%, and measure it.

### 8.5 Ads and pop-ups
The game has no ads. Purchase offers have an X in the corner and can appear after an unaffordable tap or with no tap at all (see 3b and Rule 6). The unknown-screen handler, along with `restart_app()`, is the recovery path for anything unexpected.

### 8.6 The coin economy is thin: wins net a little, losses cost the whole entry
A win refunds the entry and adds a bonus (streak coins plus coins per card removed). Your numbers give a net gain of about 15–33% of the entry per win, which matches the Naavik example (2,100 entry, 350 gained). A lost level forfeits the entire entry, and every draw or wild bought makes it worse.

Break-even win rate with no purchases is `entry / (entry + bonus)`:
- bonus = 15% of entry → about 87% of games must be won
- bonus = 33% of entry → about 75% of games must be won

The main-account session in 3e shows the scale of this: 33,900 coins of purchases against wins netting about 270–460 each. Buying draws or wilds raises that threshold, so the solver's purchases need to be worth more than they cost (see the stuck-position decision in 5.4). The hourly reward (roughly one base entry per hour) is what keeps the wallet going, so a bot that wins most games and rarely buys anything can grow its coins slowly, while one that buys often will drain them. Mitigations: log entry, purchases and payout for every game, let the economy policy in 5.7 pick the tier the data supports, and fall back to waiting for the hourly reward instead of entering a stage the wallet can't cover.

## 9. Milestones

| M | Deliverable | Done when |
|---|------------|-----------|
| M0 | Environment: emulator, game installed, ADB working, screenshot script | Can take a screenshot and tap a button from Python. **Done 2026-11-08** (COLLECT tapped through ADB on BlueStacks, 1600×900). |
| M1 | Research notes: rules, special cards, boosters, screen catalogue (resolves A1–A6) | Section 3 is fully confirmed or corrected. **Capture done 2026-11-09** (see 3e); a few open questions remain in section 10. |
| M2 | Recorder and dataset: 100+ labelled screenshots | Dataset committed. **Done 2026-11-09**: 1,401 labelled card crops in `dataset/` (the project is not a git repository yet, so nothing is committed). |
| M2b | **Collector mode** (5.9), can be built at any point after M0 | Runs for a few hours on the throwaway account, collecting every reward and tapping nothing else. **Done 2026-11-11** on the throwaway (`tools/collector.py`; 1.25 h, 1 collect, no other taps, see 13). |
| M3 | Vision v1: screen classifier and card reader | At least 99% accuracy on the golden set. **Done 2026-11-10:** board and card reading, the screen classifier, and the HUD (see 13). |
| M4 | Rules engine and simulator | Simulated games run end to end. **Done 2026-11-10** (see 13). |
| M5 | Solver V1 (greedy) in **Advisor mode** on the live game | You follow its suggestions and clear 10 levels. **Done 2026-11-11** (10 levels cleared; see 13). |
| M5b | **Auto mode**: ADB controller with human-like pacing | Clears 10 levels with you watching. **Done 2026-11-11** (`tools/auto.py`; 10 levels won with you watching, see 13). |
| M6 | Orchestrator, pop-ups, rewards, safety guard | Runs unattended for 1 hour with no purchases and no stuck states. **Done 2026-11-11** (`src/dsbot/orchestrator/`; 66 minutes unattended, 0 buys, no stuck states, see 13). |
| M7 | Solver V2/V3 and tuning | Win rate improvement shown on the simulator and live. **Simulator part done 2026-11-11:** `RolloutSolver` wins about 48.3% (mean of 5 runs, ±1) against V1's 44.8% on 2,000 levels (see 13). Live check still to do. |
| M8 | Hardening: crash recovery, hourly-reward timer, logging polish | Runs overnight. |

## 10. Open Questions

### Answered by play (2026-11-08)
- **Starting draw pile varies by level.** Counts so far: 7 (level 2), 8 (level 3), 15 (level 4), 4 (stage 6) and 10 (another game). The bot reads the count from the stack edges at the start of each level instead of assuming a number. Levels 2 and 3 were tutorials.
- **Win payout:** the coins shown on the win screen equal the **entry cost refunded, plus the coins earned from streak bonuses, plus coins for the number of cards removed**. Wins at a 1,000 entry paid 1,263, 1,326 and 1,299 coins (assuming all three were at that entry), so the net gain was about +263 to +326. An earlier win paid 2,645 at the 2,300 base entry (about +345). So a win nets roughly 15–33% of the entry, and a lost level forfeits the whole entry.
- **BlueStacks runs the game.** A fresh account was played on BlueStacks 5 (see section 3c).
- **There is no loss screen.** A level is lost when you run out of coins and cannot remove any more cards. Then you have to exit the level yourself (END LEVEL, then GIVE UP).
- There is **no move limit**, and the level goal is **always to clear every card**.
- There are **no lives**. Coins limit play, and extra draws cost coins once free ones run out.
- There are **no ads**, only purchase offers, and each one has an X in the corner.
- The special card types are the random card (which turns into a bonus card, a wild card or a shifting card), the bonus card, and the shifting card.

- **Stage costs:** tiers cost 2,300 / 4,600 / 9,200 (base × 1, 2, 4). The hourly reward was first thought to always equal the current stage's base cost, but 3d shows a mismatch at low levels.
- **Free ticket:** appears to take off one base cost per entry (inferred from the numbers, to confirm).
- **Streak:** goes up by one per board card removed without a draw, and a draw ends it. **A wild bought with the button on the right does not reset the streak, but a wild that comes from the draw pile does** (it counts as a draw). The target length is random (4–8 seen, maybe up to 10) and is visible as the row of dots.

- **A replayed level gets a new deal (2026-11-11, live run 20261111-111617):** the same level was started four times from 11:21 to 11:38. Each start had the same layout (6 face-up cards, 23 backs and 4 bonus cards in the same places, and a 16-edge pile), but different cards in every face-up slot, and a different waste (7♦, 5♠, Q♠, A♥). So the layout is fixed per level and the cards are dealt fresh each try. A replay is a new roll of the dice, not the same puzzle again. Whether the deal is tuned (adaptive difficulty) is still open.

### Still open
2. Does the game detect the emulator or ADB input over time? (The game runs fine in BlueStacks, and ADB screenshots and taps both work.)
4. Does undo reverse a Runner Card's change? (One frame sequence suggests it, unconfirmed.)
5. How do the streak-bonus coins and the per-card coins scale at tiers 2 and 3? (At tier 1 the net gain per win is about 15–33% of the entry. Log the win-screen coin amount and the entry cost for each game to build the table.)
6. Does the hourly reward stack if you leave it uncollected for several hours, or is it capped at one?
7. Is 8 really the longest streak target, or can it reach 10? Does a new target get rolled after each success or failure? (Answer by watching the dot row over a few runs.)
8. What makes offers open by themselves: giving up, returning home, low coins, or a limited-time event?
9. How often does each of the "?" card's three outcomes appear, and does it really become a Runner Card? (Bonus and wild have been seen.)
10. What caused App Player 1 to crash mid-level?

## 11. Project Layout
```
disney-solitaire-bot/
├── DESIGN.md
├── pyproject.toml
├── src/dsbot/
│   ├── device/  vision/  game/  solver/  orchestrator/  safety/
├── templates/        # card, button, and screen anchors
├── tests/
├── tools/            # recorder, template capture, replay viewer
└── runs/             # logs and screenshots (gitignored)
```

---

## 12. Sources
- Naavik, "Disney Solitaire: the hype around solitaire, demystified": https://naavik.co/digest/disney-solitaire-the-hype-around-solitaire-demystified/ (rules, loss and continue, entry-cost example)
- BlueStacks Disney Solitaire cards guide: https://www.bluestacks.com/blog/game-guides/disney-solitaire/ds-cards-guide-en.html (checked, but it does not cover the special cards)
- Disney Solitaire fandom wiki, Levels page: https://disneysolitaire.fandom.com/wiki/Levels (could not be fetched)
- Everything else comes from your own play and screenshots on 2026-11-08.

## 13. Build Status and Handoff (2026-11-10)

Start here when picking the project up in a new conversation.

### Environment
- WSL Python venv at `.venv` (`.venv/bin/python`, tests with `.venv/bin/python -m pytest tests`).
- ADB is BlueStacks' own `HD-Adb.exe`, run from WSL against `127.0.0.1`. Set `DSBOT_ADB_SERIAL` to choose the instance.
- **Port 5555 (`Pie64`, "BlueStacks App Player"):** throwaway account, level 55ish. **Port 5565 (`Pie64_1`, "App Player 1"):** the user's main account, level 208ish. Both are 1600×900 at 240 dpi.
- **Never tap on the main account** except through Collector mode's single COLLECT tap (Rule 8 in 3b). `dsbot.safety.Guard` enforces this: `AdbDevice.tap()` refuses, and the guard refuses every tap on port 5565 except COLLECT with `Policy(main_collect=True)`. Automation on the main account needs the user's explicit go-ahead each time.
- The recorder only reads the screen: `DSBOT_ADB_SERIAL=127.0.0.1:5565 .venv/bin/python tools/recorder.py`. Stop it with Ctrl+C or SIGINT.

### What exists
| Path | Purpose |
|---|---|
| `src/dsbot/device/adb.py` | `AdbDevice`: `connect()`, `screenshot()`, `tap()` |
| `src/dsbot/vision/cards.py` | `find_cards()`, `straighten()`: fully visible white faces at any tilt |
| `src/dsbot/vision/reader.py` | `CardReader`: rank and suit, returns unknown rather than guessing |
| `src/dsbot/vision/board.py` | `BoardReader.read(image)` returns a `Board`: objects, covering, playable list, waste, draw pile |
| `src/dsbot/vision/digits.py` | `DigitReader`: rounded HUD numbers from a glyph mask, one 0–9 template set for dark and light text; refuses unclear glyphs |
| `src/dsbot/vision/hud.py` | `HudReader.read(image)` returns a `BoardHud`: coins, undo and wild (present, price, free uses), the +N draw offer (price and N), END LEVEL, and the streak (dots, filled, reward). `read_home` returns coins, stars, level, COLLECT (ready, amount, position) or the Next Bonus countdown in seconds. `read_stage` returns cost (0 with a free ticket), the ticket flag, multiplier buttons, TRY AGAIN, and the PLAY position |
| `src/dsbot/game/cards.py` | Ranks 1–13, the rank circle (`adjacent`, `shift`), the 52-card deck |
| `src/dsbot/game/state.py` | `GameState`: board cards with `covered_by`, blockers (portraits, carpet roll), waste, draw pile, streak, economy. Hidden things are `None` |
| `src/dsbot/game/rules.py` | `Rules` (the unconfirmed rules as switches), `legal_moves`, `apply(state, move, oracle)`. An `Oracle` supplies whatever becomes visible: revealed cards, draws, "?" outcomes, the next streak |
| `src/dsbot/game/simulator.py` | `generate(seed, LevelSpec)` makes a level and its hidden `Deal`; `play` and `run_many` run games with a policy; `greedy_policy` and `random_policy` are baselines |
| `tools/simulate.py` | Win rate and coins for a policy (`solver` by default, or the `greedy` and `random` baselines) over N levels; `--rules` replays the same levels with each unconfirmed rule flipped |
| `src/dsbot/game/bridge.py` | `to_state(board, hud, entry, seen)` returns a `Reading`: the `GameState` (card ids are `Board.objects` indices), `issues`, and whether the pile shows its 16-edge cap |
| `src/dsbot/solver/greedy.py` | `GreedySolver.advise(state)` returns an `Advice` (move, reason, planned run, draw odds). It is also a simulator policy. `SolverConfig` holds the tuned weights, the reserve and a spending cap |
| `src/dsbot/safety.py` | `Guard(device, screens, huds, boards, Policy)`: the only way to tap (`AdbDevice.tap()` refuses). `guard.tap(Tap(button, at, screen, price), exit_path=False)` and `guard.back()` check Rules 1–8 on a fresh screenshot, raise `Refused` with the reason, and log every decision with its screenshot to `guard.jsonl`. See *Safety layer* below |
| `src/dsbot/advisor.py` | `Advisor.step(image)`: classify, wait for a settled board, convert, solve, and return a `Suggestion` with a one-line text and tap target. `annotate()` draws the run on the frame |
| `src/dsbot/orchestrator/loop.py`, `tools/auto.py` | The orchestrator (M6) and its command line: plays the throwaway through the guard for a set time |
| `tools/advisor.py` | Advisor mode: watches BlueStacks (never taps) or replays `--frames runs/<dir>`; `--entry`, `--save` |
| `src/dsbot/vision/screens.py` | `ScreenClassifier.classify(image)` returns the screen class, its anchor scores, the close X position, and `permitted` (Rule 6 buttons) |
| `tools/screenshot.py`, `tools/recorder.py` | Capture |
| `tools/labeler.py` | `extract` and `serve`: the local labeling page |
| `tools/card_templates.py` | `build` writes templates, `eval` measures the reader |
| `tools/screen_templates.py` | `build` cuts the screen anchors and streak reward icons from fixed recorded frames |
| `tools/digit_templates.py` | `build` writes `templates/digits/` from the hand-read numbers, `eval` measures the reader leaving out one recording at a time |
| `templates/cards/`, `templates/bonus/` | 13 rank, 4 suit and 3 bonus-digit templates |
| `templates/digits/`, `templates/hud/` | Ten digit templates, and the draw, wild and coins streak reward icons |
| `templates/screens/` | Gear, "?", coin, LEVEL, WILD and close X anchors, with masks for the X and LEVEL |
| `dataset/` | 1,401 straightened cards, `index.json`, and append-only `labels.jsonl` (later batches override earlier ones). `screens.jsonl` holds a reviewed screen class for all 2,529 frames, with the 14 real-money offer frames flagged `offer`. `hud_numbers.jsonl` holds 559 hand-read numbers (board coins, prices, badges, +N, home coins, stars, level, COLLECT amount, and `null` where no number shows), `hud_streak.jsonl` 100 reviewed streak reads, and `hud_screens.jsonl` the reviewed read of all 245 home and stage frames |
| `src/dsbot/solver/rollout.py` | `RolloutSolver` (V2, M7): a `GreedySolver` that picks each free move by sampled playouts of the hidden cards. `RolloutConfig` holds the playout count and score |
| `tests/` | 153 passing tests (about 7–8 min). The board, screen and advisor tests need the recorded frames in `runs/`, including the live frames in `runs/advisor/` |
| `runs/` | About 2,600 recorded frames. `20261109-002032` was never reviewed and may show a login, so it is left out of the dataset |

### Measured results
- **Card reader:** testing each recording with templates built from the others, 1,388 of 1,391 labelled cards were read correctly, 0 were wrong and 3 were unknown. All 10 unreadable examples were refused. This only covers cards that stayed still for two or more frames, so always read a settled frame.
- **Runner direction (`runner_step`):** correct on the 4 labelled runners and on sample frames of both directions, including blank mid-change frames. 2 false alarms in 1,387 normal cards. Evidence is thin, and a mid-change frame can read wrongly (a K in `20261108-194331` frame 541 read as down on a board whose runner rose).
- **Covering:** checked against 658 real reveals across all recordings. 604 (92%) were consistent with the prediction, 44 (7%) had no known cover and 10 (1.5%) contradicted it. This check is lenient where the cover is another back, so treat `covered_by` between backs as approximate. `covered_by` from face-up cards is the reliable part.
- **Speed:** about 140 ms per frame for a full board read, next to about 1 s per screenshot.
- **Screen classifier (2026-11-10):** run on all 2,529 frames (excluding `20261109-002032`): 1,818 board, 211 home, 181 transition, 160 unknown, 61 popup, 54 win, 33 stage select, 11 board dialog. Every frame in each non-board class was checked by eye on contact sheets, and the unknowns all were too. Boards were checked by sampling and by brightness: the gear is 0.97–1.08 of its template on boards and 0.2–0.4 under every dialog. No frame was put in a class that permits more taps than its real one. The one known miss is a fading TRY AGAIN popup read as POPUP, which is the safe side. About 25–55 ms per frame.
- **HUD reader (2026-11-10):** digits, testing each recording with templates built from the others: 209 of 212 hand-read numbers right, 0 wrong, 3 refused (a coin flying over a price and the coin bar pulsing or sliding in). On all 1,818 board frames: coins unreadable on 1, no single-frame coin glitch anywhere, and every price read is one recorded in 3d/3e (undo 50–1,200, wild 500–5,800, +5/+6/+7 draws at 600–4,600). END LEVEL and the +N badge agree on every frame but one, where END LEVEL shows before the badge has animated in. The streak tracker is read on 91% of board frames and refused on the rest (dots growing, fading or covered by coins). Of 100 distinct tracker states it was checked against by eye, two early mistakes (a fading end dot) were fixed by requiring the dots to be centred. About 12–15 ms per frame.
- **Home and stage reading (2026-11-10):** digits, held out by recording, now 554 of 559 right, 0 wrong, 5 refused. All 211 home frames: balance and level always read, stars refused once (a sparkle). The 115 distinct balance, star and level combinations were checked by eye. The Next Bonus countdown read on 208 frames, and countdown plus the frame's clock time stays within 3 s of one target per bonus cycle, across recordings, moving on exactly where a collect happened. The two COLLECT frames read 1,800 (level 42) and 2,300 (level 192). All 34 stage popups read the right cost, ticket, multiplier and TRY AGAIN, with the PLAY point inside the button.

### Known limits of the board reader
- Face-up cards partly under another card are not detected. They cannot be played yet, but they disappear from the count.
- Bonus digits have templates for +1, +2, +3 and +5. +4 returns `bonus=None`, so capture a fully visible example.
- A wild buried in a board stack is only seen when a full card is visible.
- `piece` detection has some false positives from table glare. They are not used for covering, so they are harmless for now, but do not rely on piece counts.
- Portrait slots and fill progress are not read.
- The draw pile count is the number of visible edges. It behaved correctly in play (it dropped by one on most draws) but was not checked against a known total.
- The "?" card's third outcome (a Runner Card) has not been observed.

### How the screen classifier decides (first rule that matches)
1. A red close X in the top half (red blobs of 45–95 px, then a masked template at 8 scales) means **POPUP**, or **STAGE_SELECT** if the coin bar stays lit while the LEVEL button and gear are not. Offers, events, JOIN US!, scene task lists and Puzzle Collection all land in POPUP, which permits only the X or back. Offers are not told apart from other popups, because they permit the same thing.
2. A lit gear means **BOARD**. WILD is measured but not required, because its free-use badge and animations hide it.
3. A lit coin and LEVEL arrow (masked so the level number does not matter) means **HOME**.
4. A dimmed gear and no X means **BOARD_DIALOG** (NEW ITEM!, NEW CARD!, ARE YOU SURE?). It permits PLAY only. GIVE UP is not in the list yet, so the exit path (Rule 2) has to add it deliberately.
5. Curtain red over 85% of the frame, or an empty table with no anchors, means **TRANSITION**. Curtain at both sides with no anchors means **WIN**.
6. Everything else is **UNKNOWN**, which permits only back. That includes the Daily Gifts calendar before its X shows, Your Rewards, Scene Complete, Set Complete, cutscenes, Memory Lane, and homes covered by reward animations.

### Known limits of the screen classifier
- Only BlueStacks at 1600×900 has been seen. Other sizes are resized, which is untested.
- A home covered by coin or star animations reads as UNKNOWN until it settles. The orchestrator should wait and classify again rather than press back straight away.
- Daily Gifts has no class of its own, so claiming it is not possible yet.
- `20261109-002032` is still unreviewed and not in the labels.
- Every new recording should go through the same review: classify it, render contact sheets per class, and add any new offer frame to `screens.jsonl` with `offer: true`.

### Known limits of the HUD reader
- The ticket count ("1 left") is in a thinner font and is not read; only that a free ticket applies (cost 0). One ticket frame has been seen.
- The stage popup's multiplier tier is not read from its bar. Only tier 1 has been recorded (1,200, 1,500 and 2,300), so the cost is the guide: 2× or 4× the base means a higher tier.
- The countdown assumes m:ss or mm:ss. An hours format has not been seen and reads as None.
- TRY AGAIN is told from PLAY by how much white text the button holds (a width cue, not reading the words). Only two TRY AGAIN frames exist.
- The free-use badges and +N use the same digit templates as prices. They read right on every example, but only 1, 2, 3 (badges) and 5, 6, 7 (+N) have been seen, and the +N scores (0.77–0.91) sit close to the 0.75 threshold. A badge of 10 or more has not been seen.
- When a free-use badge shows, no price is read for that button (none is shown). Whether the price returns exactly when the badge runs out is per 3e, not measured.
- Read a settled frame: the coin bar pulses and the prices change while coins fly. Agreement between two frames is the safe check before spending.
- Button positions for taps are still fixed boxes in `hud.py`, not measured per frame.

### Rules engine and simulator (M4, 2026-11-10)
**Modelled as confirmed (3a, 3e, 10):** plays one rank up or down on the circle; anything plays on a wild; draws end the streak and a bought wild does not; streak rewards on a full row; runners shift by one per play or draw and wrap; a "?" resolves once nothing covers it; portraits lift when their piece cards are gone; +N draws can be bought only once the pile is empty; giving up forfeits the entry; a win pays entry plus coins per card plus streak coins.

**Found in the recordings for M4:** no board frame shows the same rank and suit twice (303 frames checked), so levels deal from a shuffled deck without repeats. A level needing more than 52 cards starts a second deck, which is a guess. The 45 recorded level starts have 13–35 cards (about 26), only 4–9 of them fully visible face-up, pieces at 33 of 45 and bonus cards at 13. Generated levels match: 12–42 cards (about 25), about 6 exposed face-up.

**Guesses, as switches on `Rules` or values on `LevelSpec`:** whether a bonus card counts for the streak (yes), whether a bought wild moves runners (no), whether streak draws and wilds go on top of the pile (yes), coins per card (5), the "?" odds (45% bonus, 45% wild, 10% runner), special-card rates, streak coin amounts (20, 30, 50), and the starting pile size (14–22). The pile cannot be measured from frames because its art shows at most 16 edges, and most recorded starts showed all 16. A board wild plays on anything and turns the waste wild, which has not been seen played.

**Baseline results** (2,000 levels each, main-account prices: entry 2,300, wild 5,800, +5 draws for 4,600; about 17 ms a game):
- Greedy, never buying: wins 41.5%, about −1,290 coins a level.
- Greedy, up to 12,000 coins of purchases a level: wins 66.8%, about −5,420 coins a level.
- Greedy at throwaway-account prices (wild 800, +5 for 600) with up to 3,000 a level: wins 87.4%, about −1,110 a level.
- Flipping each unconfirmed rule changes the win rate by at most 1 point, so none of them needs settling before M5.

These say little about the real game yet: the baseline is not a solver, and the starting pile size and coins per card are guesses that move both numbers. They are a yardstick for M5, not a prediction.

### Known limits of the rules engine
- Undo is not modelled (Rule 4: never used), and neither are ticket entry or tier choice.
- The red carpet is a single roll that lifts once the left columns are cleared. The real carpet unrolls column by column.
- Purchase prices are fixed within a level. Undo's price is known to rise, and whether the wild and draw prices do is not known.
- Runners move only while face-up. The tutorial-level rules (levels 1–3) are not modelled.
- There is no bridge yet from the vision readers (`Board`, `BoardHud`) to a `GameState`. M5 needs it.

### Solver V1 and Advisor mode (M5, 2026-11-10)
**Converter (`bridge.py`):** each board object becomes a card whose id is its index in `Board.objects`, so a move's tap point is that object's centre. Pieces and portraits are left out: the cards under a portrait or the carpet are not drawn at all, so they are missing from the state until they show, and the solver replans every frame anyway. A card whose rank read but whose suit did not still plays (only rank matters). Unread prices stay `None`, which makes them unbuyable, and an unread coin balance reads as 0.

**Solver (`GreedySolver`):**
- *Plays:* a depth-first search over the visible board, plays only, at most 400 states. A face-down card turned over in the search counts as a reveal but stays unknown, so nothing hidden is used. A run scores 1 per card plus `reveal_weight` (2.0) per reveal; the first play of the best run is suggested.
- *Stuck:* draw while the pile has cards; then a free wild; then the cheaper of a bought wild and the +N bundle by coins per unlock (a draw's odds are the unseen cards next to an exposed rank, and the streak a draw would break is added to its side). It gives up instead when the reserve (one entry) would be broken, a spending cap would be passed, or the estimated cost to finish (unlocks needed = cards left / `cards_per_unlock` 2.0) exceeds what a win pays back.

**Simulator results** (2,000 levels not used for tuning, seeds 10000+):

| Policy | Wins | Coins per level | Spent per level |
|---|---|---|---|
| Main-account prices, baseline greedy, never buys | 40.1% | −1,326 | 0 |
| Main-account prices, baseline greedy, 12,000 budget | 64.3% | −5,624 | 4,888 |
| Main-account prices, **solver** | **44.5%** | **−1,218** | 0 |
| Throwaway prices, baseline greedy, 3,000 budget | 86.0% | −1,181 | 1,128 |
| Throwaway prices, **solver** | 72.9% | **−579** | 349 |

At main-account prices the solver never buys: a 5,800 wild is worth more than any win pays (about 2,400), and the 12,000-budget baseline shows what buying costs. Reveals matter most: with `reveal_weight` 0 the solver wins 5–6 points less. Every policy loses coins on average because, in the simulator, wins without buying stay under the roughly 87% break-even of 8.6. Whether that holds in the real game depends on the guessed pile size and coins per card. The simulator's win bonus (about 150–200) is close to the recorded +190 to +345.

**Board reader fix found by M5:** a bonus card showing less than its full face, with nothing else on top, was read as playable. It is now taken to lie under the backs it touches (`20261109-023040`: a +5 under two backs, played only once both had gone). On a sample of 16 such frames this was right in 15. The miss was a fully visible +4 with a coin animation over it.

**Replay against recorded play** (`tools/advisor.py --frames`, 1,326 board frame pairs, every frame trusted as settled): of 754 suggested plays, you made that play in 517 (69%) and a different play in 150 (20%). When it said draw, you drew in 477 of 571. Every disagreement sampled by eye (12 frames) was two moves inside one 2-second recorder gap (play then draw, or draw then play), not a wrong suggestion. All suggested plays checked were legal.

**First live session (main account, 2026-11-10, read only):** the advisor ran through several levels while you played. Runners were the weak point, and three fixes came out of it:
- *Runners not read:* a runner's moving chevrons tint the top of its face, so the white mask stopped below the corner index (an outline 134 px tall instead of about 164) and the card read as unknown. A face shorter than 1.5× its width that does not read is now stretched upward to full height and read again (`_stretch_up` in `board.py`). Upward only, so a card whose bottom is covered by another card is never stretched onto that card. In the live session this took unread cards from 14 to 0 of 207. On all recorded board frames it recovered 34 cards; all were fully exposed and nearly all were runners.
- *Runner direction flickering:* the chevrons fade in and out, so `runner_step` is often 0 on a runner, especially a red one. The advisor now remembers where each runner was seen in the level and its direction, and gives a card at that spot (within 30 px) the same direction. The memory clears between levels.
- *Plans named runners by their current rank:* a planned run now names each runner as it will look when you reach it, marked "(runner up)" or "(runner down)". Before, "play 8♠, then 6♣" meant the card that would by then show 7♣.

**Second and third live levels (2026-11-10):** more fixes from what you saw:
- *Runner tracking by rank* (`RunnerTracker` in `advisor.py`) replaced the position memory. That memory had passed a runner's label to the card that turned up under it (a plain 7♣ shown as "runner up"). A runner keeps its spot and suit and moves 1 rank per move, so a card whose rank moved by 1–3 at the same spot (within 20 px) is a runner going that way. One whose rank stayed put while the waste changed is not, whatever its chevrons show. Chevrons are used only until the rank has had a chance to move. It updates on settled frames only.
- *Cards on the red carpet:* cleaning up the face mask eats the thin cream strip round a red corner index, and a bonus card's "+" can join on. So a Q♥ over a +5 was dropped (its outline failed the solid-rectangle test), and a 5♦ over the other +5 got an outline 196 px tall that did not read. Both +5s then looked free, and the advisor said to play one. Now an unread outline that is too tall is trimmed from either end (`_refits`), and a second pass (`_rescued_faces`) opens the mask with a 25 px kernel and rebuilds a card-sized box from the clean width and bottom edge. That pass keeps only solid, card-proportioned faces that touch no other card outline, so a face partly under another card is still left out. A bonus card showing its full face is now covered by any read face-up card that overlaps it.
- *Bonus card under whole backs (live 16:38):* a +5 showing 3,049 px of its face, under four whole backs and a K♣, was offered once the K♣ was played, because the backs were read as lying under it. For a part-hidden bonus, a touching back now lies on top if it is whole (12,000 px or more), if something else also covers it, or if the bonus has no other cover. Only a back cut short with nothing else on it lies under the bonus.
- *Tilted and shaded cards (live 16:43):* a tilted 10♥ on the carpet was not seen, because the big red "10" opened a hole into its mask through the eaten corner, so "draw" was suggested with the 10♥ playable. The K♥ and 2♣ beside the carpet roll were in its shade (brightness 184–205) and not white enough. The rescue now tries every blob of the plain mask, the harder-opened mask and a paler mask (brightness 170 or more, saturation 45 or less), and takes the convex hull of each (cards are convex). A blob counts as a face only if it has card width, 1.25–1.75 proportions, a hull filling 90% or more of its box, 55% or more solidity, and no other card outline overlapping it. On all recorded board frames it now adds 239 cards. A sample of 40 were all whole faces read correctly; one was probably a card in motion.
- *"?" cards in plans:* a run that uncovers a "?" printed it as "card 34". A plan now ends there ("…, which frees a ? card"), since what it turns into is unknown until it shows.
- *Row of overlapping +1 cards (live 19:51):* eight +1 cards in a row, each under its neighbour nearer the 7♠ in the middle. The outer ones were offered as free, and no +1 read. `templates/bonus/bonus_1.png` had been cut from a +5 with a coin badge, so it is now a +1 cut from this frame. Bonus faces that sit side by side with their rims overlapping are now ordered (`_link_bonus_seams`): at each seam only the top card's gold corner bracket shows in full, so the seam's top corner is matched against `templates/seam/left_on_top.png` and its mirror (0.91–1.0 against 0.73–0.82 here). If neither side wins by 0.05, both cards count as covered. Plans now group repeats ("play 7♠, then the +1 card x8").
- *Puzzle frame (live 19:57):* the square purple inside of the puzzle frame in the middle of the board passed as a "+?" bonus card. Only tall purple shapes over 15,500 px (portraits) were dropped. Now any purple shape over 15,500 px is dropped; a bonus face is about 12,800 px. Across all recordings the only such shapes are portraits, puzzle frames, a shop tile and a purple effect.
- *Repeated draws (live 2026-11-11):* the log printed a suggestion only when its text changed, so two draws in a row with the same odds showed as one "draw". It now prints once per new board (text, waste card and pile size).
- *Card under a played card taken for a runner (live 00:22):* J♦ and then 10♠ were played, and the 9♦ under the J♦ turned up two ranks lower in the same suit, so the tracker called it "runner down". Real runners move at most 0.6 px between frames in all recordings, while the card under a played one sits 18 px or more off. So `TRACK_SLACK` is now 6 px (was 20). A tracked card that is now the waste also counts as played.
- *Half-finished puzzle picture (live 00:22):* the purple strip left in the puzzle picture (219 × 87 px) read as a "+?" card. Purple shapes longer than 190 px, or inside the puzzle frame's brown border (found as a 250–350 px square), are no longer bonus cards.
- *Free +N draws (live 00:41):* a red badge on the +5 card means free bundles, and no price shows. The offer was dropped as unpriced, so when stuck the advisor would never have suggested it. The badge is now read (`draw_free` in `hud.py`), the bridge passes the offer at price 0, and when stuck with an empty pile the solver uses free draws first, then a free wild, then compares buys (the spend order in 3). The plan says "tap the +N draws". Free wilds (the red badge on the wild button) were already read and used.
- *Free wild when it finishes (live 02:33, from you):* one Q♣ left, 2 free +5 bundles and 3 free wilds, and it said use the free draws. Five draws at 16% finish only about 58% of the time, while a wild is sure to, and the free draws carry over to later levels. Now, stuck with an empty pile, a free wild comes first if the wild and then the best run from it clear the whole board (`wild_finishes`). Otherwise free draws still go first.
- *Undo is not advised:* free and paid undos are read, but the rules engine has no undo move, so the advisor never suggests one.
- *Empty pile read as full (live 01:14, the 16,000 buys):* once the pile runs out, the blue +N card takes its place and the pile reader counted it as 10 cards. So the advisor kept saying "draw from the pile", printed once and then suppressed as a repeat, and never weighed buying against giving up. The price under the +N card ("16,000") did not read either, because the card's thin white outline ran into the digits. Now the bridge takes the pile as empty whenever the +N offer or END LEVEL shows (both appear only then), and the price mask is opened with a 3 px kernel. That reads 16,000 and every older offer price the same as before. At 01:14:57 it now says give up (about 39,200 to finish against the payout).
- *Puzzle frame missed (live 02:22):* the square frame's brown border ran into other brown things on the board, so the box test missed it. The last purple quarter of its picture read as a "+?" card, and the "?" card poking out below the frame looked free. The frame is now also found by its top-left ornament, matched on the frame-colour mask (`templates/puzzle/corner.png`: 0.97–1.0 on real frames, 0.69 or less on anything else in the recordings). It becomes a portrait object, and the bridge marks anything partly under a portrait as covered (`UNDER_PORTRAIT`) until the portrait goes.
- *Draw odds late in a level:* once nearly the whole deck has shown, the few unseen cards gave odds like 100%. Below 10 unseen cards the odds now use a full deck, since a level can need a second one.
- *Saved frames* are named to the millisecond, raw (`.png`) next to annotated (`_advice.jpg`). Names to the second had let a later frame overwrite the one a suggestion came from.
- Board reads now take about 230 ms (was 140).

**Replay after these fixes** (all recordings, every frame trusted as settled): 27 of 1,326 suggestions changed. In 9 a play was found where it used to say draw, and in every one it was the card you played. 10 suggestions to play a covered bonus card became draw or another play, matching what you did. The 4 that now say draw where you played next were all a draw and a play inside one recorder gap. Overall, 526 of 751 suggested plays (70%) match your move, up from 517 of 754. Replays cannot give a win rate, since the recorded outcomes came from your moves. The live check is the measure.

### Safety layer (2026-11-11)
`dsbot.safety.Guard` is the only way to tap. `AdbDevice.tap()` raises, and the real tap (`_guarded_tap`) needs a token only the safety module holds. That guards against mistakes, not against code written to get round it. Each `guard.tap(Tap(button, at, screen, price))`, in order:
- **Stops** if `runs/STOP` exists, if taps come within `min_interval` (0.4 s), or if there are more than `max_per_minute` (60).
- **Rule 8:** taps only on `Policy.serials` (the throwaway, 5555). On the main account (5565) everything is refused except COLLECT on home with `main_collect=True`, and back is never allowed there.
- **Rule 6:** takes a fresh screenshot and classifies it. The screen must be the one the caller named, and the button must be on that screen's `PERMITTED` list, plus `buy_draws` on boards, `play_stage` on the stage popup, and `give_up` on the dialog only on the exit path. Pop-ups, offers and unknown screens allow only the close X or back (Rules 1 and 3). Home allows only COLLECT and the level button (Rule 7).
- **The tap must land on the button as it shows now:**
  - a free card, bonus, wild or "?" (inside its outline, not covered);
  - the draw pile, refused once the +N card is there (it is a buy);
  - the close X within 40 px of where it was found;
  - COLLECT within 40 px of `collect_at`, on purple;
  - the stage's green PLAY within 40 px;
  - GIVE UP and PLAY on the ARE YOU SURE? dialog, by box and colour;
  - on the win screen, only the empty floor under the rewards.
  Any button without a check is refused.
- **Rule 2:** END LEVEL and GIVE UP only with `exit_path=True`.
- **Rules 4 and 5:** undo is never tapped. For a wild or +N draws, the price and balance are read from the same screenshot. A free use (red badge) costs nothing. Otherwise it must cost what the caller expected, leave `reserve`, and stay within `max_spend_level` and `max_spend_session`. Both caps default to 0, so nothing is bought unless the caller allows it. The stage entry needs the cost read and covered by the balance.
- **Logging:** every decision, tapped or refused, goes to `guard.jsonl` with its screenshot.

Tests (`tests/test_safety.py`, 23) run on recorded frames with a fake device. They include a sweep showing that on every captured real-money offer, every button at several points is refused except the close X.

### Auto mode (M5b, 2026-11-11)
`tools/auto.py --levels N --cap COINS` plays the throwaway through the guard. It finds the throwaway by instance name in BlueStacks' config, and never uses `DSBOT_ADB_SERIAL`. It does the same per screen as the advisor's suggestion, with a 0.8–2.2 s pause and ±4 px jitter before each tap. After a move it waits up to 4 s for the board to change before acting again, and it never taps the same non-board button twice within 6 s. It stops on `runs/STOP` (checked by the guard too, so the stop takes effect even mid-pause), after 5 refused taps in a row, on a dialog it did not open, or on an unknown screen that back does not clear. Logs, with every screenshot, go to `runs/auto/<timestamp>/guard.jsonl`.

**First runs (throwaway, cap 0, 03:24–04:26):** 6 levels, 3 won and 3 given up, with 315 taps and 0 coins spent on buys. Entries were 1,500 each. Coins went 16,972 → 16,580 before the last win's payout, including a 1,800 hourly COLLECT at the start (by you, or the game). Each give-up came when the cheapest way on (+5 for 2,400, or a wild for 3,000) passed the 0 cap. A move takes about 8–10 s (the pause, the guard's screenshot, the settle check), so a level takes 7–20 minutes. Every refusal (6) was the screen changing during the pause, and none was a wrong tap. Found and fixed during the run:
- *YOUR REWARDS!* (chests after a level, "tap to collect") was unknown, so it stopped there. It is now `Screen.REWARDS`, found by the title (`rewards.png`) or by "TAP TO COLLECT" once the chests open (`collect_text.png`, 0.97–1.0 on the screen against 0.55 or less on everything else labelled). Its one permitted tap is the empty floor. 11 recorded frames were relabelled from unknown.
- *No confirm dialog on the throwaway:* END LEVEL went straight to the stage popup (TRY AGAIN), presumably because no chase run was at stake. So give-ups went uncounted, and the level was replayed. A give-up now counts when END LEVEL leads to the stage popup or home.
- *PLAY tapped twice* 5 s apart on the stage popup (04:09). Fixed with the 6 s repeat wait.
- *The throwaway came up on port 5556* with 5555 offline. Rule 8 now goes by BlueStacks instance name (`throwaway_serials()`, `main_serials()`), and the main account's rules win if a port is ever claimed by both.

**Pacing (from you, 2026-11-11):** the moves were good, but the pacing wasn't human: every card of an obvious run got the same 0.8–2.2 s "thinking" pause and a full re-read. Now only the first move of a plan, and any draw or other decision, gets that pause. The rest of the planned run is tapped 0.3–0.7 s apart without replanning (`_rest_of_run`), up to a "?" card, and capped at 2 more cards when a runner is on the board, so the runner tracker never sees a jump of more than 3 ranks. The guard still checks every one of those taps on a fresh screenshot. A chained card that is not free yet gets one retry after 0.5 s, and then the run is dropped and replanned. Those misses do not count toward the 5-refusal stop. Screenshots are also faster: the raw frame gzipped on the device (`screencap | gzip -1`) takes about 0.55 s through WSL against about 1.0 s for a PNG, with PNG as the fallback.

**Faster runs (04:37–04:49):** 2 more levels, both won in about 5 minutes each, against 7–20 before. 34 of the 61 card taps were quick taps in a planned run, and none of those missed. No coins were spent. M5b stands at 5 of 10.

**After a wild (from you, 2026-11-11):** any card plays on a wild, so the run that follows a wild (free or bought) is queued as quick taps too (`_run_after_wild`: the solver's best run from the state with the wild on the waste). With one card left, the last card goes 0.3–0.7 s after the wild instead of after a settle and a thinking pause.

**A hard level (09:07–09:26):** the same level was lost 5 times in a row (1,800 entry each, 9,000 in all), each time with the pile empty and 2–3 cards left. The run at a 3,000 cap (from you) found a solver bug: when stuck, it picked the cheapest option per unlock *before* checking the cap and reserve, so a 3,600 wild over the cap hid +5 draws for 2,900, and it gave up. Options the cap or reserve rules out are now dropped first (test `test_cap_rules_out_the_wild_but_not_the_draws`). Even so it would have given up: 2,900 for an 86% chance of a 1,800 payout costs more than it brings back. Auto mode also keeps the solver's spending limit at the level cap less this level's buys (`left_to_spend`), since the board does not show what was spent, and takes `--reserve`.

**Hard levels: a finishing wild only (from you, 2026-11-11):** +N draws rarely win a level, so with `SolverConfig(finishing_wild_only=True)` (`auto.py --finishing-wild-only`), once stuck with the pile empty and no free use left, the solver buys a wild only if the wild and the run from it clear the board. It then buys whatever the payout, within the cap and reserve. Otherwise it gives up so the level is replayed. It never buys +N draws in this mode. Run with a 7,000 cap. `--wins N` stops once N levels are won, so replays do not count against `--levels`.

**Reveals in ties (from you, 09:26 and 09:36):**
- *09:26:* on 8♣ it played 9♦ (nothing under it), then 10♦, then 9♥, when 9♥ first would have shown its two face-down cards first. Each later step of a run now counts 0.999 (`LATER`; 0.99 was tried first and was strong enough to tip a run that was not tied), so among runs of equal worth the one that reveals sooner wins. On 20261110-200727/001722 two runs tie at 15 (K♦ first: 7 cards and 4 reveals; K♥ first: 3 cards and 6 reveals), and K♥ now goes first.
- *09:36:* on A♦ it played a bare 2♦ over a 2♠ lying on a face-down card. That tilted card is shrunk by the 2♠, and the backs rule ("whichever shows more of itself is on top") took a neighbouring back to be on top of it, so no reveal counted. Now a face-down card that loses one of several covers earns `partial_weight` 0.5.

On 600 simulated levels, the tie-break alone was level (264/600 at main-account prices; 440 → 444 at the throwaway's). Partial credit 0.5 gave 270/600 and 446/600 (264 and 444 without it; 1.0 gave 268 and 446), the same with `LATER` at 0.999.

**M5b done (09:50):** the 10th win came from the first finishing-wild buy. Stuck with the pile empty, the solver bought a wild for 3,600 because the wild and a 10♦ cleared the board. The guard allowed it (cap 7,000, reserve 2,000), and the 10♦ followed 3 s later as a chained tap. Across all of M5b: 10 levels won and 9 given up (the most was the one hard level, lost 5 times before it fell). 3,600 coins were spent on buys. There was no wrong tap, and every refusal was the screen changing under a tap.

**Scene tasks (live 04:48):** after a win, the scene's task popup ("HAKUNA MATATA", 0/10, tasks for 1 and 2 stars) kept coming back after a short cutscene. The game was waiting for a task to be done. Auto mode only closed it, so it went round until 5 refusals stopped it (each X tap found the cutscene on the guard's screenshot). Now:
- `Screen.SCENE_TASKS` is recognised by "SCENE PROGRESS" (`scene_progress.png`: 1.0 on all 14 recorded scene popups, 0.54 or less on every real-money offer). 14 frames were relabelled from popup.
- It permits close, back and `scene_task`. The guard allows `scene_task` only on a green 170–240 × 75–115 px button in the task rows (`scene_task_buttons`), and only when the star cost on it (`task_cost`) and the balance (`read_home().stars`) both read and the balance covers it. It costs no coins.
- Auto mode does the first task the stars cover, and closes the popup if none is covered. Unknown screens now get 25 s (was 15) before back, since scene cutscenes run about 10 s.

### Orchestrator (M6, 2026-11-11)
`src/dsbot/orchestrator/loop.py` (`Orchestrator`, `RunConfig`, `Stats`) now holds the Auto mode loop, and `tools/auto.py` is a thin command line over it. Per screen it does what M5b did, plus what an unattended hour needs:
- **Time limit:** `--minutes M` (default 60 unless `--levels` or `--wins` is given). Once it passes, no new level starts and the run ends between levels. A level in play gets `grace_minutes` (20) more, then the run stops wherever it is.
- **Low coins:** if the stage popup's cost is more than the balance, it closes the popup and waits on home for COLLECT, looking every 60 s (or at the countdown plus 10–90 s), instead of failing on PLAY. It plays again once the balance covers the cost.
- **Dialogs it did not open** (NEW ITEM!, NEW CARD!, or an ARE YOU SURE? it did not ask for): it taps their green PLAY, which only carries on with the level. The guard now finds that button by colour and size (`dialog_play_button`: one green blob of 240–330 × 105–155 px in the dialog area), because it is centred on NEW ITEM! and NEW CARD! at about (801, 712), and at about (972, 682) on ARE YOU SURE?. The old fixed box would have refused the first two. Before, Auto mode stopped on them.
- **Unknown screens:** a frame is saved to `unknown/` every 30 s for review. Back is pressed after 25 s, and again after 50 s, and then it stops. That is at most two backs, since a back on a home that has not been recognised could leave the game.
- **Watchdog:** it stops after 240 s with no change of screen, no new board read and no tap (waiting for COLLECT does not count as stuck). It also stops when the same non-board button on the same screen has been tapped 8 times in 10 minutes, for example a popup that keeps coming back. Five refusals in a row still stop it too.
- **ADB:** a failed screenshot is retried, with `adb connect` again after every third failure in a row. The watchdog ends a run where it never comes back.
- **Summary:** `runs/auto/<timestamp>/summary.json` holds levels, wins, give-ups, taps, refusals, coins first and last, entries paid, buys, collects, minutes waited, dialogs, popups, unknown frames, ticks per screen class and why it stopped. It is rewritten after every level. It also lists every give-up (`give_ups`): the level number, its entry, the cards it could see at the END LEVEL tap (all of them, face up, and exposed), the pile, coins, the wild price and +N offer, and the solver's reason. The board frame is saved in `give_ups/`. Cards under a portrait or the carpet are not drawn yet, so the real number left can be higher. These rows are for checking whether losses end just short more often than the simulator's random deals do.

Tests: `tests/test_orchestrator.py` (7) drives the loop on recorded frames, with a scripted device and a fake clock. It covers waiting for COLLECT when the stage cannot be paid, dismissing NEW ITEM!, unknown-screen backs and stop, a popup loop, the time limit between levels and mid-level, and the give-up row. That last test found a bug: a frame that ended a level (the stage popup after END LEVEL) went straight on to start the next one before the level and time limits were checked. Now the limits are checked again after each frame is read. `tests/test_safety.py` has a dialog PLAY test.

**Live hour (throwaway, cap 0, 11:16–12:20): M6 passed.** It ran 66 minutes unattended and stopped on its own with "60 minutes up". It played 14 levels, winning 4 and giving up 10, and spent 0 coins on buys. It made 690 taps with 8 refusals and no backs, and had no stuck states. One hard level took 5 tries (11:21–11:48). Coins went 24,639 → 8,095, read on the last board before the final win's payout: 25,200 in entries, with one 1,800 COLLECT at the start. The 8 refusals were 6 chained cards not yet free (a run waiting for an animation) and 2 level taps while reward animations covered home. The 12 "unknown" frames were all plain black fades between levels, and each cleared by itself within a few seconds. The level-limit bug (fixed above, but still in this run's code) started one more level just after the hour. That level was won within the grace time. Zero buys loses coins here: about 1,800 per give-up, against roughly +300 per win.

Not yet handled: Daily Gifts is closed with its X, not claimed (it has no class). An app crash or Android's launcher reads as unknown, so the run stops (M8). Ticket and tier choice are left to the game: it plays whatever the stage popup shows.

### Collector mode (5.9, M2b, 2026-11-11)
`tools/collector.py --hours H` (default 15) runs on the throwaway, which it finds by instance name. `--main` runs it on App Player 1 instead, and only with your go-ahead for that run. `dsbot.collector.Collector` looks once a minute. When COLLECT shows on home, it waits a random 60–300 s. It then checks that a fresh screenshot 2 s later still shows COLLECT, and taps it through the guard, which checks a third. About 4 s later it reads the new balance.
- **Its only input is COLLECT.** The guard's new `Policy.only` setting refuses every other button and back, whatever the screen. `Collector` will not start without `only={"collect"}`. On the main account the guard also needs `main_collect=True` (Rule 8).
- **It never closes, navigates or opens anything.** If a popup, a board or anything else covers home, it does nothing and saves one screenshot each time the screen changes. A popup can cost collects, never coins.
- **It stops** after the set hours, on `runs/STOP`, after 3 refusals in a row, or when the instance has not answered for 10 minutes.
- **Logs** go to `runs/collector/<timestamp>/`: `collects.jsonl` (amount, balance before and after, screenshot), `guard.jsonl`, and `summary.json`.

Tests: `tests/test_collector.py` (7). They cover one collect after the delay and never sooner, nothing at all over an offer, a board or a home that is still counting down, a stop when the instance goes, the main account refused without `main_collect` and allowed with it, and the guard refusing every other button and back in this mode.

**Live on the throwaway, 2026-11-11 17:38–18:52** (`runs/collector/20261111-173840`, `--hours 1.25`): it ran the full 1.25 h and stopped on time. COLLECT showed at 18:34:52 and was tapped 296 s later, at 18:39:50, for 1,800 coins (balance 20,107 → 21,907). That was the only tap in `guard.jsonl`: 0 refusals, 0 backs, and home was never covered. M2b is done on the throwaway. A run on the main account still needs your go-ahead.

**Closing pop-ups (`--close-popups`, from you, 2026-11-12):** a popup over home had cost collects, since Collector mode only waited. With `--close-popups` it taps the close X of a pop-up or scene task list that has stayed up for 60–120 s (so not one you are reading), once a fresh screenshot shows the X within 40 px of where it was. The stage popup is never closed, since you open it yourself, and back is still never pressed. After 4 closes in 10 minutes without home staying, it leaves pop-ups alone until that window has passed. On the main account the guard allows this only with `Policy(main_close=True)`, which `--main --close-popups` sets (`MAIN_CLOSABLE` in `safety.py`). The X check is the same one that refuses every other button on all captured real-money offers. Tests: 4 more in `tests/test_collector.py`.

**Main account, 16 h with `--close-popups` (your go-ahead, started 2026-11-12 17:38, `runs/collector/20261112-173817`):** an earlier run without it (17:28–17:38) made one collect of 2,400 and then sat behind a popup. The new run closed a "New Update Available" popup at 17:39:38 with its X, at (1525, 72). **Result:** it ended at 09:41 on 2026-11-13 after 15 collects of 2,400 (36,000 coins), balance 458,933 → 494,933. It closed 13 popups, with no refusals and no other taps.

**Faster closes and tap to continue (from you, 2026-11-24):** on the main account it sat behind a Trivia Time intro and an Archers Tournament intro ("TAP TO CONTINUE" / "Tap to Continue", no X), and you asked it to clear ads faster. Pop-ups now close after 10-20 s instead of 60-120 s, with up to 8 closes in 10 minutes (was 4; ads come in chains). `--tap-continue` taps (800, 842) on a rewards or tap-to-continue screen that stays up 10-20 s; both text styles are templates (`continue_text`, `continue_text_small`) and read as `Screen.REWARDS`. On the main account the guard allows this only with `Policy(main_continue=True)`, which `--main --tap-continue` sets. Live 02:12: tapped through Archers, then closed the popup behind it. Tests: 3 more in `tests/test_collector.py`.

**Back on the scene view (from you, 2026-11-24 02:20):** the scene itself (coin bar and star counter, no buttons, no X), which only back leaves, held the main account from 01:44 to 01:53. It is now `Screen.SCENE_VIEW` (lit coin, lit `star` template, no LEVEL), whose only permitted input is back. Over the saved frames it matches all 28 such unknown frames (scene views and the collection shelf) and one home mid-zoom; the 19 labelled frames of the same kind now accept it. `--scene-back` presses back once the scene view has stayed 10-20 s; `Guard.back()` now classifies a fresh screenshot before the device rule, and on the main account allows back only on the scene view, with `Policy(main_back=True)`. It counts towards the same 8-in-10-minutes limit as closes. What back does there has not been seen yet (no earlier back was on a scene view). Auto mode handles the scene view as it did when it was unknown (wait, then back). Tests: 2 more in `tests/test_collector.py`. Restarted 02:33 with `--main --close-popups --tap-continue --scene-back`.

**Main account, 2026-11-24 01:37-05:00 (your go-ahead: "Set the collector to run until 5am"):** `--main --close-popups`, then from 02:12 also `--tap-continue` (`runs/collector/20261124-*`).

### Solver V2: rollouts (M7, 2026-11-11)
`dsbot.solver.rollout.RolloutSolver` subclasses `GreedySolver`. When at least one play is open, it scores each legal play in 24 sampled worlds. In each world, the face-down cards and unknown pile cards are dealt from the cards not yet seen, and a fast greedy playout finishes the level without buying. It plays free cards first, then the play that frees the most cards, then draws. Every candidate is scored on the same worlds. A win scores 1, and a loss scores 0.3 × the share of cards cleared. With no play open, it falls back to V1's stuck logic (draw, boosters, buy or give up), so the economy rules are unchanged. It returns one move at a time with no planned run, so Auto mode taps once and replans every move. Each decision takes about 0–50 ms (95th percentile 49 ms, max 163 ms), against 13 ms for V1. That is small next to a screenshot.

The playout is a cut-down copy of the rules for speed. Runners keep their current rank, "?" cards count as free +0 cards, and streak rewards are left out.

**Simulator results** (main-account prices, no buying, seeds 10000–12000, the same levels for every row):

| Policy | Wins |
|---|---|
| V1 (`GreedySolver`) | 44.8% |
| V2, 24 playouts, also tries drawing while a play is open | 42.7% |
| **V2, 24 playouts (default)** | **49.1%** (51.3% and 46.8% on the two halves) |
| V2, 64 playouts (first half only) | 51.2% (vs 51.3% at 24) |
| V2, 12 playouts | 46.7% |
| V2, 24 playouts, clear weight 1.0 | 49.5% |
| V2, 12 playouts, clear weight 0 / 1.0 | 45.0% / 46.4% |

At throwaway prices (500 levels): 75.2% against 73.2%, spending 309 a level against 336. Holding a card back by drawing was worse, likely because the playout policy is too weak to value the held card, so it is off (`draw_while_plays=False`). Coins per level improve from −1,211 to about −1,100, which is still a loss: free play stays below break-even in the simulator.

Run it: `tools/simulate.py --policy rollout [--rollouts N] [--clear-weight W] [--hold]`, `tools/advisor.py --solver rollout`, `tools/auto.py --solver rollout`. Tests: `tests/test_rollout.py` (4). They check legal moves through whole levels, the same choices from the same seed, that changing the hidden deal does not change the move, and a legal suggestion on a recorded board.

**Where the losses are** (600 levels, seeds 10000–10599, no buying). Every loss ends with no play and an empty pile.

| | V1 | V2 | V2 knowing every hidden card |
|---|---|---|---|
| Wins | 44.0% | 50.2% | 51.5% |
| Wins, levels with a portrait or carpet (419) | 37% | 42% | 41% |
| Wins, levels without (181) | 61% | 68% | 75% |
| Losses with 1–2 cards left | 121 | 93 | 111 |
| Losses with 11+ cards left | 106 | 97 | 86 |
| Cards left that are still face-down | 77% | 77% | 78% |
| Cards left under a portrait or carpet | 61% | 60% | 63% |
| Draws that gave no play | 59% | 56% | 54% |

Knowing the hidden cards adds only about 1 point, using the same playout method, so most remaining losses are the deal, not choices. Most of them come from portrait and carpet levels. About a third of losses end 1–2 cards short, where a wild would finish if buying were allowed. In the simulator, blockers are modelled roughly (the carpet is one roll), so the portrait share is the least certain number here.

Ideas not yet tried: a stronger playout policy (V1's reveal weights), rollouts for the stuck decisions (buy or give up), modelling runners in the playout, and chained taps along the rollout's most common continuation.

### Draw fairness and card counting (2026-11-12)
Every recorded folder was read frame by frame (35 folders: the main account's recordings and Advisor sessions, and the throwaway's Auto runs). A draw is two consecutive reads with the same board, a pile one shorter and a new waste card. That gave 998 draws: 37 wilds, 7 redrawn after an undo, and 954 others. For each one, the chance it plays (from the cards not yet seen, `draw_odds`) was compared with whether it played on a face-up exposed card.

| Draws | Count | Expected | Actual |
|---|---|---|---|
| All | 954 | 49.7% | 53.0% (+2.3 sd) |
| 1–3 cards on the board | 212 | 25.9% | 27.8% |
| 1–2 cards left in the pile | 80 | 26.0% | 25.0% |
| 16+ cards on the board | 254 | 63.1% | 70.5% (+2.6 sd) |
| Main account | 455 | 52.9% | 58.9% (+2.8 sd) |
| Throwaway | 499 | 46.8% | 47.7% |

- **No sign of steering against the player near the end.** Draws with 1–3 cards on the board or 1–2 left in the pile play as often as chance says.
- **Draws are, if anything, a little better than chance early in a level and on the main account.** This is weak evidence (about 2.5 sd among several cuts), and the main account's draws were your own, so which draws were made is not random.
- **Ranks and suits drawn are even.** Ranks give chi² 7.8 on 12 df; suits 153/155/181/167 give chi² 3.0.
- **Undo keeps the pile order.** At `runs/20261109-002032/000004` a Q♠ was drawn, undone, and drawn again 4 frames later.
- **One deck, then a second (fixed 2026-11-12, see below).** Repeats of a card already seen this level are 2–7% while fewer than 36 cards have been seen, which is about the misread rate. That rules out cards drawn at random from a full deck, which would give 21–59%. Repeats rise to 27% at 36–45 seen and 88% at 46+. That fits a level dealt from one 52-card deck, board first, with a fresh deck once it runs out: face-down board cards use up the first deck before they are seen. `draw_odds` and `RolloutSolver.unseen` switch to a full deck only once fewer than 10 cards are unseen, so late in a level they wrongly rule out cards already seen. 
**Second-deck fix (2026-11-12).** `greedy.first_deck_left` gives the first deck's unseen cards and how many of them are left for the pile: the unseen cards minus the face-down board cards, which come from the first deck too. `first_deck_weight` is the chance the next unknown pile card is still from the first deck. It is 1 while 10 or more are left and falls linearly to 0 as they run out. `draw_odds` blends the unseen cards with a full deck by that weight. Each rollout world draws its pile from the first deck with that chance, otherwise from a fresh deck, and its face-down board cards always come from the first deck. Scored against the 954 recorded draws (Brier score, lower is better):

| Rule | All | Folder half A | Half B | 36+ seen | Mean |
|---|---|---|---|---|---|
| Old (full deck once under 10 unseen) | 0.2166 | 0.2164 | 0.2167 | 0.2244 | 49.7% |
| Hard switch at 0 left | 0.2182 | 0.2195 | 0.2175 | 0.2275 | 50.3% |
| **Blend over the last 10 (used)** | **0.2143** | 0.2147 | 0.2141 | 0.2200 | 50.1% |
| Always a full deck | 0.2213 | | | 0.2258 | 45.6% |

Actual: 53.0%. The hard switch is worse live because the board reader misses face-down cards it cannot see (fully buried, or under a portrait or the carpet), so it trusts a handful of leftovers too long. Blends over 5–20 cards, and counting face-down cards ×1.5 or ×2, all scored about the same (0.2142–0.2171). Every rule still under-predicts by about 3 points.

In the simulator, which counts every face-down card, the blend and the hard switch play the same. V2 at main prices: 47.7% and 47.9% (blend, two rollout seeds) against 47.6% (hard switch). At throwaway prices, V2 scored 76.0% and −503 a level, against 75.2% and −523 before; V1 scored 74.6% and −563 on 1,000 levels. Tests: `test_second_deck_starts_once_face_down_cards_use_up_the_first`.

**Rollout noise.** The same V2 on the same 2,000 levels, with only the rollout random numbers changed, scored 49.1%, 49.3%, 47.6%, 47.7% and 47.9%. That is about ±1 point run to run, so V2's gain over V1 is about +3.5 points (mean 48.3% vs 44.8%), not the +4.3 from one run. Compare V2 settings over several rollout seeds.

### M7 live check (2026-11-12, throwaway, cap 0, `--solver rollout`)
**Result:** 34 levels over about 4.5 hours of play (17:53–22:46, seven runs in `runs/auto/20261112-*`): **14 won (41%)**, 20 given up, 0 coins on buys. M6 with V1 won 4 of 14 (29%). With these sample sizes the difference is not significant (Fisher's exact test, p about 0.5), so V2 is at least as good live, not yet shown to be better. The simulator's 48% at main-account prices sits within the range. Of the 20 give-ups, 12 ended with 1–3 cards visible (5 with one card), where a finishing wild (`--finishing-wild-only`) would often win; 4 had 11 or more. Coins went 51,547 → 26,900: 63,000 in entries, with 5,400 collected. There were 1,658 taps and 22 refusals, all the screen changing under a tap or a chained card not yet free. Five reader faults turned up and were fixed (below), one stuck home needed a restart, and each fix has a test. Later runs had all fixes, and the last two hours ran to time with no stop. Run 6 started at 20:37 and run 7 at 21:41.

**Finishing-wild-only run (2026-11-13 11:04–12:08, `--finishing-wild-only --cap 8000`, `runs/auto/20261113-110415`):** 11 levels, **4 won** (2 of them with a bought wild, 4,000 each), 7 given up. The session cap defaults to the level cap, so the two wilds used it all, and the last give-up (1 card left, wild 4,200) was over the cap. Coins went 37,769 → 19,113: 22,300 in entries and 8,000 on wilds. The other six give-ups had 2–7 cards left, where one wild would not clear the board. At 4,000–4,200 a wild costs about two entries, so in coins it only pays when a replay would likely lose twice. The run also met a new screen. **Daily Gifts** (a new day, live 10:54, which stopped an earlier run as unknown) is now `Screen.DAILY_GIFTS`, matched by its title (`templates/screens/daily_gifts.png`; only those frames match among 4,228 recorded). Its one permitted tap, `day`, must land on today's tile under the green DAY header (`daily_gift_tile`), as the user said. It took DAY 3 (+5,000) live. "BOOST YOUR REWARDS" (tap to continue) is still unknown, but back clears it.

**Stuck on a +3 under piece tiles (17:53–17:56, `runs/auto/20261112-175309`):** at the start of a level, a +3 sat between two orange piece tiles above it and two below, with the 10♣ over the lower two. It read as a free "+?" (there is no +3 template) and was tapped 30 times with no effect, until it was stopped by hand. The watchdog did not catch it, because a card tap counts as progress. As everywhere on these boards, a lower row lies on the row above it, so the lower tiles cover the +3, and the +3 covers the upper ones (notched where its bracket sits). The bonus card's gold brackets are drawn over both. Fixes:
- *Reader:* a piece tile of 3,500 px or more (whole tiles are 4,980–5,800) touching a bonus or "?" card from below now covers it (`_pieces_on` in `board.py`), and the bridge keeps that cover as `UNDER_PIECE`. The size floor is there because a bonus card's own corner brackets can pass as a 1,750 px "piece" (`20261109-005034/000216`, a free +2 you played next). Across all recordings the rule fires in only 3 places: this +3, a portrait's unfilled purple read as a bonus with a tile inside the frame (now covered, which is right), and that +2 (now free again). Test: `test_a_bonus_under_piece_tiles_is_not_offered`.
- *Auto mode, a dead-tap net:* if a card play leaves the settled board exactly as it was, it is noted. On the second at the same spot (within 30 px), the spot is ruled out for the rest of the level (`Advisor.dead`, the bridge's `DEAD` cover), and `summary.json` counts `dead_spots`. One miss is allowed because the game may not take a tap. Test: `test_a_card_that_does_not_play_is_ruled_out_for_the_level`.
- *+3 template:* `templates/bonus/bonus_3.png` was cut from this frame. On all 127 whole bonus faces in the recordings, every one that read before (18 +1, 70 +2, 23 +5) reads the same, and the best +3 score on any of them is 0.838 (threshold 0.85). It also reads a +3 in `20261108-185140/000109` at 0.975 that never read before. +4 still has no template.

**Half-filled portrait read as "+?" (19:20 and 19:25, `runs/auto/20261112-185008`):** the unfilled top of a tall portrait (15,273 px of purple, just under the 15,500 px cut for portraits) was offered as a bonus card. Its brown frame runs into the table, and the square puzzle frame's corner ornament does not match it (0.48), so neither check caught it. The dead-tap net ruled the spot out after two taps each time. Now a purple shape of whole-face size (11,000 px or more) must hold a white "+N": the white share in its hull is 0.124 or more on all 111 faces that read, and 0.014 or less on half-filled portrait purple (13 frames, checked by eye). One without becomes a portrait object, so the cards under it count as covered (`_glyph_share`, `MIN_GLYPH` 0.05). Test: `test_half_filled_portrait_purple_is_not_a_bonus`.

**Waste unread, 30 minutes lost (20:05–20:37, `runs/auto/20261112-193422`):** after "play 10♠ (runner down)", the mask cleanup cut into the 10♠ on the waste round its thick "10" (10,400 px of face against the 12,000 minimum), so `find_cards` dropped it. The bridge then gave no state ("waste card unreadable"), the advisor no suggestion, and Auto mode waited. The stall watchdog never fired, because the board's signature kept flickering and each change counted as progress. Fixes:
- *Waste rescue:* when the waste is missing or unread, the face-mask blobs at the waste spot are taken as whole faces by their hull (`_waste_faces` in `board.py`), as `_rescued_faces` already does on the board. Frame: `runs/screenshots/20261112-waste-10s-unread.png`. Test: `test_a_waste_card_cut_by_its_glyph_still_reads`.
- *No-suggestion watchdog:* a board that gives no suggestion for `NO_ADVICE` (120 s) in a row saves the frame to `unknown/` and stops the run. Test: `test_a_board_that_gives_no_suggestion_stops_the_run`.

**Red runners unseen (20:42, `runs/auto/20261112-193422`):** the 2♥ and 8♦ runners were not detected at all. Each one's pink chevrons join its red rank and cut a deep U into the face mask, leaving 8,200–8,600 px, under the rescue pass's 9,000 minimum. The solver could not play them, and a +3 under the 2♥ looked free (the dead-tap net ruled it out). `RESCUE_AREA` now starts at 8,000. On all recordings this adds 21 cards: all whole red runners, every rank, suit and direction right (checked by eye on a contact sheet). Test: `test_red_runners_whose_chevrons_cut_the_mask_are_seen`.

**Home stopped taking the level tap (18:42–18:50, `runs/auto/20261112-183302`):** after a win, then INVITE FRIENDS and PUZZLE IS CLOSING! (both closed with their X), home looked normal but ignored the level button. That was 8 taps in 76 s, and the loop rule stopped the run. Five minutes later it was the same: the game was in front, with no ANR. A force-stop and relaunch (done by hand once, on the throwaway only) fixed it, and the game came back with a "New Update Available" popup. That is now built in: `Guard.restart_app()` force-stops and relaunches the game. It is refused on the main account always, in Collector mode (`Policy.only`), and past `Policy.max_restarts` (default 0). Auto mode restarts the game when the level button has been tapped `LEVEL_STUCK` (4) times in 10 minutes without the stage popup, up to `--restarts` (default 2) per run, then waits 30 s. After that it stops as before. Every restart is logged in `guard.jsonl`. Tests: `test_home_that_ignores_the_level_button_gets_one_restart`, `test_restart_is_never_allowed_on_the_main_account`. This is the first piece of M8.

**Stronger playout, tried (2026-11-12):** the playout was given a bonus for a card that leaves another exposed card playable next ("keep the run going"). Over 2,000 levels × 2 rollout seeds at main prices: weight 0 (current) 48.45%, 0.5 48.27%, 1.0 48.20%. No gain, inside the ±1 point noise, so it was not kept.

### Known limits of the solver and advisor
- A runner whose direction never reads in a level is treated as a normal card. Its rank is still re-read on every frame.
- *Daily chase event (from you, 2026-11-11; for later, M7 and Auto mode):* the second icon from the top on the right of the home screen, at about (1525, 190), is the day's chase event. On 2026-11-11 it was a trident with a countdown under it (01:07:55, ending with the day's other events). The theme changes daily: Balloon Chase, Honey Chase, Inferno Chase, Rainbow Chase (Rainbow Chase was also seen as a popup, 3b). It tracks wins, with a green arc round the icon filling as progress (about 40% here), and giving up normally ends the run of wins and loses the extra gold it pays. It is not always worth chasing, but losing a level has a small extra cost beyond one wild or a draw, so a give-up should not be valued at the entry fee alone. The give-up rule ignores this for now. To do: read the arc (or the event's own screen) to know when a run is in progress, find what it pays, and add that to the win side when deciding whether to buy or give up. Screenshot: `runs/screenshots/20261111-chase-home.png`.
- V1 has no lookahead into hidden cards. V2 (`RolloutSolver`, see *Solver V2* above) samples them, but its playouts ignore runners' movement, "?" outcomes and streak rewards, and it still never holds back a card (trying that made it worse).
- The "+N" bonus count is unknown on part-hidden bonus cards. A playable bonus with an unread N counts as +0.
- Unlocks needed (`cards_per_unlock`) is a single tuned constant, so the buy-or-give-up line is rough.
- The stage cost is taken from the last stage popup seen in the session, or `--entry`. Without either, a win is valued at 0 and nothing is bought.
- Live mode waits for two identical board reads (about 1 s extra). It has not been run live yet.
- The tap targets for the HUD buttons in `advisor.py` are for drawing only and are not measured.

### G8: usable by others (started 2026-11-24)
- **Advisor speed.** Measured over 63 saved frames: screenshot about 0.55 s (ADB through WSL), screen classify 70 ms, board read 490 ms median (2 s at worst), HUD 34 ms, solver under 50 ms (V1 and V2). A suggestion also waits for two identical reads, so about 2-5 s after the board settles. The board read is the cost. First fix: `_link_covers` made a 1600x900 mask per object and compared every pair over the whole frame; `_BoxMask` keeps each mask to its bounding box and compares only where boxes meet. Over 1,271 recorded board frames the reads are identical and the median read went from 457 to 359 ms. Next: `_find_puzzles` and the card-matching templates, and whether one settled read can replace two.
- **Settings (`src/dsbot/config.py`, `dsbot.toml`).** BlueStacks' adb and config are found on Windows or WSL; instances are listed by display name; `device`, `protect` and `throwaway` come from `dsbot.toml` (see `dsbot.example.toml`). This machine's `dsbot.toml` protects Pie64_1 and 5565 and names Pie64 as the throwaway, so Rule 8 is unchanged here. Without a `dsbot.toml`, nothing is protected and Auto mode has no device, so it will not start. Tests in `tests/test_safety.py`. Still to do: `dsbot devices`, `--device` on Advisor and Collector, a `dsbot` command (pip entry points), a README, and a clean-install check.

**Main-account protection lifted (2026-11-24, the user's word).** `dsbot.toml` no longer
protects App Player 1 and the guard's hard-coded 5565 check is gone: protection now comes
only from `protect` in dsbot.toml. The main account is an ordinary instance (`device` there),
so `dsbot collect` runs on it with no `--main`. Spending caps, the only-these-buttons limits,
STOP, pacing and the per-screen checks are unchanged; Auto still plays only on `throwaway`
(Pie64). To restore: `protect = ["Pie64_1", "127.0.0.1:5565"]`.

**CLI (2026-11-24).** `pip install -e .` gives `dsbot devices | advise | collect | auto`
(src/dsbot/cli.py; mains moved to src/dsbot/commands/, tools/*.py are shims). `--device`
takes a window title, instance name or serial (src/dsbot/devices.py). The 05:00 main
collector run: 2 collects, +5,200; a scene view at 04:00 was home sliding in after the daily
reset and cleared by itself (back never pressed); a "Chef's Kitchen is open" event intro
(COOK! button, no X) sat 04:05-04:32 untouched.

**G8 progress (2026-11-24).** README.md written (install, set up, each mode, safety). A clean
copy of only src/, templates/, tools/ and pyproject.toml installs in a fresh venv and runs
`dsbot devices`, `advise --frames` and live `advise`; nothing at run time needs runs/ or dataset/.
Advisor capture now prefetches the next screenshot on a thread while the current one is read
(0.67 -> 0.52 s a frame; a screenshot is ~0.33 s, 0.2 s of it BlueStacks' own screencap), so a
suggestion comes ~1.5 s after the cards stop. Any capture error other than adb's now ends it
(it had left the reader waiting forever). Still open: the tests read 1,171 frames (1.3 GB) from
runs/, some from the main account, so they cannot ship as they are; a trimmed fixture set is
needed (the user decides what may be shared). Untested: Windows-native Python, other display sizes.

**Tests on throwaway frames only (2026-11-25, the user's call).** The tests read recorded
frames from `tests/frames/` (or `DSBOT_TEST_FRAMES`), laid out as under runs/, built by
`python tools/test_frames.py`: it runs the suite against runs/, records every frame read,
refuses if any is from the main account (`MAIN_SOURCES` in tests/conftest.py: runs/20261109-*,
runs/advisor/*, screenshots/20261124-*), and copies the rest at full PNG compression (700
frames, ~0.5 GB). Labelled sets (screens, HUD numbers, card crops) are filtered to the
throwaway; the card test now holds out 20261108-194331 (still >=99%, no misreads). Every
single-frame test on a main frame was moved to a throwaway frame with the same feature
(checked by eye), with three exceptions dropped for want of one: the red-carpet cards over
bonuses, the tilted/shaded carpet cards, and the same-suit card under a played runner. Also
not covered now: the mixed-case "Tap to Continue" (continue_text_small), the WIN screen with
the Play Services banner, and a priced undo (the throwaway's undo is always free).
Two reader bugs turned up on throwaway frames; both fixed 2026-11-25:
- bonus cards fanned in an arc (20261123-013126/013233: six +1 round a K♠, tilted 10-30°)
  got no seam links, since `_link_bonus_seams` wants level tops, so the outer +1s read as
  free. `_link_tilted_seams` turns each tilted pair upright and checks the bottom seam, where
  arc cards overlap, against templates/seam/arc_left_on_top.png (cut from that frame's four
  seams; held out one at a time, all four right by 0.07-0.10). Level rows are unchanged.
- a ? card under a back was never marked covered: backs were skipped for ? cards. Now a ?
  showing less than a whole face (FULL_QUESTION_AREA 12,000; whole is ~13,200) is under the
  backs it touches, as bonus cards already were. A free ? always shows its whole face, so
  the rule never covers a free one.
A shared copy of dataset/ should leave out the main account's 563 crops (crops/20261109-*)
and its label rows; the tests already skip them.

### Milestone log (the old *Next steps* list, kept for its notes; current to 2026-11-23)
1. **M3, M4 and M5's code are done:** vision, the rules engine and simulator, the converter, Solver V1 and Advisor mode.
2. **M5 live check (needs you):** run `DSBOT_ADB_SERIAL=127.0.0.1:5565 .venv/bin/python tools/advisor.py --save` (read only, safe on the main account), follow its suggestions, and clear 10 levels. Note any suggestion that looks wrong; `--save` keeps the annotated frames under `runs/advisor/`. **Done: 10 of 10 levels cleared on 2026-11-11.** In the last four, coins went 142,040 → 69,806, about 18,000 a level. Near the end of each, once the pile ran out, +N draws were bought for about 16,000 (it shows as the pile jumping from 1 to 10+ and the coins dropping by 16,000). The advisor misread the empty pile as full and kept saying draw (fixed, see *Empty pile read as full* below); it now says give up at those moments.
3. **Safety layer: done 2026-11-11** (`src/dsbot/safety.py`, see *Safety layer* above). M5b (Auto mode on the throwaway through the guard) is done too, 2026-11-11. M6 is done (2026-11-11, see *Orchestrator* above): `tools/auto.py --minutes 60` ran an hour unattended on the throwaway with no buys and no stuck states. Next: Collector mode or M7.
4. **Collector mode (5.9, M2b): built 2026-11-11** (see *Collector mode* above), tested on the throwaway first. Running it on the main account needs your go-ahead.
5. **M7:** V2 rollouts are built and beat V1 on the simulator (about 48.3% vs 44.8%, see *Solver V2*; the second-deck fix is in, see *Draw fairness*). **Live check done 2026-11-12:** 14 of 34 won with no buys, against M6's 4 of 14 (see *M7 live check*). A stronger playout was tried and gave nothing. Next: a run with `--finishing-wild-only --cap 7000`, since 12 of 20 give-ups were 1–3 cards short; rollouts for the stuck decisions (buy or give up); a +4 template.
6. **M8 (started):** `Guard.restart_app()` restarts the game when home stops taking taps (throwaway only, `--restarts`). Daily Gifts done 2026-11-13 (tap the green day). **Crash recovery done 2026-11-14:** before each back on an unknown screen, `AdbDevice.game_in_front()` (read only: `pidof` and the focused window in `dumpsys window`) says whether the game has crashed, or Android's launcher or an "isn't responding" dialog has the screen; if so the game is restarted through the guard (throwaway only, counted against `--restarts`) instead of pressing back. Tested with stubs, and read live as True on the throwaway; no real crash has been seen yet. "BOOST YOUR REWARDS" is now read as a tap-to-continue rewards screen (`templates/screens/boost.png`, only its own frames match). **Free entry ticket centred (2026-11-14):** after the DAY 4 gift the cost line was only the FREE tag, centred; `TICKET_TAG` is now (780, 860, 650, 950) (only those frames change among 128 stage frames). Daily Gifts' header for today is green on some days and purple on others; both are taken. **Multipliers (2026-11-15, the user: "the bot should be able to handle this"):** the throwaway unlocked them at level 90, with a two-step tutorial that blocks other taps: "Play on Mega Mode" with a hand on + (`mega_hint` template), then "Play this round for free with higher rewards" with a hand on PLAY at Mega (`free_round_hint`; the cost line shows placeholders). The bot taps + only for the first, PLAY at Mega only for the second (the guard takes the game's word that it is free, price 0), and otherwise plays the base tier only: when − is lit (blue, `MULTIPLIER_MINUS`, `StagePopup.above_base`) it taps − first, and the guard refuses PLAY above the base, and after any + until a − (`Guard.raised`). Live 09:06: the free round was won, then the next popup got − and PLAY at 2,100. **Overnight run (2026-11-15 09:06–19:11, `runs/auto/20261115-090637`, cap 0, rollout):** 575 minutes unattended, 44 levels, 8 won, 36 given up, no crashes, restarts or stuck screens; coins 25,642 → 2,127 (21,800 collected). From 10:21 one ring-shaped level was lost 27 times running with 9–12 cards left; from about 11:40 it was broke and played one try per hourly collect. The user then won that level on the first try without spending, (the run took the last three moves while waiting for COLLECT, so a run and a person shared the device for a minute: pause the run before playing by hand). **Cause: a reader fault, not the solver.** On the ring layout the face-up cards are tilted about 45 degrees; the mask cleanup takes the whole index corner and the rest of a +3 glyph joins on, so the face failed the solid-rectangle test and was not seen. 11 of the 35 give-ups had a playable card (6♠ on 7♣ eight times). The deals on that level repeat (the same give-up positions recur), so the bot lost the same deal the same way. Fix: in the rescue pass, the harder-opened mask accepts a hull fill of 0.78 (`MIN_CUT_FILL`, a five-sided hull; the face must still read), and boxes too wide for their height get two card-width boxes against either side (`_narrowed`). Checked over the recordings up to 2026-11-09 so far (the full scan is slow): 21 distinct added cards, every one read correctly by eye, none lost. Test: `test_cards_tilted_45_degrees_in_the_ring_are_seen`. M8's overnight run counts as passed (it ran the night unattended); the win rate needs a new run with this fix. **Free gifts with CLAIM (2026-11-23, the user: it "gets stuck on every new free claim thing"):** WELCOME BACK! (a reward ladder) and CHRISTMAS SPARK ("here's a free gift") each stopped the 3 h run as unknown. Any screen with no close X whose one big green button (250-400 x 80-160, in the lower middle) has white text matching the word CLAIM (`templates/screens/claim_word.png`, 0.93-1.0; green PLAY buttons score 0.56 at most, threshold 0.8) is now `Screen.CLAIM`, where the only permitted tap is `claim`; the guard re-finds the button (`claim_button`) and checks the tap is on it and green. A button showing a price or any other word is not taken. Live 01:31: two gifts claimed in a row, then play went on. Tests: 4 in `tests/test_orchestrator.py`.

### Next steps, in order (rewritten 2026-12-03)
Milestones M3-M7 are done, and M8 is done except for the items below. G8 (usable by
others) is the current work.
1. **Reader fixes checked live: done 2026-12-03.** Throwaway Auto run 02:27-05:19
   (`runs/auto/20261203-022723`, cap 0, rollout; stopped by the user after level 30 with
   runs/STOP): 18 of 30 won (13 in a row to level 134, then 5 of 17 on levels 135-140), 0 spent,
   coins 123,739 -> 131,608, no backs, restarts or dead spots, 1 refused card tap (a runner
   still sliding). Re-reading its 280 board frames that held a ? or a tilted bonus: a ring of
   +1 cards round a 3♣ (03:25:38) read all covered and none was tapped (they went with the 3♣);
   ? cards under backs read covered in every frame (levels 122 and 137-140), and no ? was ever
   tapped. 6 of 12 give-ups were 1 card short with the pile empty and a 5,500 wild over the cap.
2. **Wait for a settled screen before tapping a pop-up's X or the level button: done
   2026-12-03 (code and tests; not yet run live).** In the 2026-12-03 run 21 of 1,282 taps were refused, all by the guard's own re-check:
   8 were the X of the "Level N / TRY AGAIN" popup read as an ordinary popup while it slid in
   after a give-up (the guard saw stage_select), 2 the X of YOUR REWARDS! as it faded in,
   10 the level button as a reward flew in or a JOIN US! popup opened over home, and 1 a
   runner still sliding (3♥). The 32 unknown frames were all in-between frames (home with its
   HUD faded, black loading frames, cards flying, the win star, a popup zooming in); none led to
   a back. Fix: in the orchestrator, act on a popup's close X and on home's level button only
   after the same screen reads on two frames in a row, as the board already does.
   Done: `Orchestrator.settled()` (src/dsbot/orchestrator/loop.py). Home's level button (and
   COLLECT) waits until home has read with the level button in one place for `SETTLE_HOME`
   2.5 s; a popup's X until the popup has read with its X in one place (`SETTLE_PX` 12) for
   `SETTLE_POPUP` 1.0 s, so a popup still sliding in never settles. The log shows home's
   overlays arriving 2-3 s after home first reads. Each refused tap had cost only ~3 s (a pause
   and the guard's screenshot), not 10, so the gain is fewer refusals counting towards
   MAX_REFUSALS and cleaner logs, against ~2 s more per level start. Collector mode has its own
   loop and is unchanged. Tests: `test_a_screen_read_in_passing_is_not_tapped`,
   `test_a_settled_screen_is_tapped_after_its_wait` (both fail with the waits set to 0).
   **Live check 2026-12-04 01:08-02:09** (`runs/auto/20261204-010813`, 60 min, cap 0, rollout;
   a first try at 01:06 stopped on the loading screen, see step 4): 6 of 10 won (all 4 give-ups
   1 card short), 0 spent, no backs or restarts. Refused taps: 0 on a popup's X (10 in 30 levels
   on 12-03), 3 on the level button (10 in 30 on 12-03), 0 other (5). The 3 left are step 3.
3. **The coin anchor misreads home when a cloud is behind it: done 2026-12-04, checked live.** The 3
   level taps refused on 2026-12-04 (01:20:22, 01:33:55, 01:51:03, each ~25 s after a win) were
   on plain, undimmed home frames that the guard's own read called unknown: LEVEL matched at 1.0,
   but `coin` scored 0.61-0.73, under MATCH 0.75, so the "lit coin and LEVEL" rule failed.
   `templates/screens/coin.png` has no mask, so the sky round the coin is matched too, and
   drifting clouds there pull the score down (0.88-0.90 on clear sky). The settle wait cannot
   help, since the guard reads a fresh frame. On 12-03 about half of the 10 refused level taps
   were this (bright coin, score 0.40-0.64) and the rest real dimming (brightness 0.26-0.40,
   rightly refused). Fix: a `coin_mask.png` covering only the coin disc, as `level` and `close`
   have; then check every recorded home, board, stage and popup frame classifies as before
   (or better) and add a test on these three frames (copy them into tests/frames/).
   Done: `templates/screens/coin_disc_mask.png` (the coin alone). A plain coin mask broke stage
   select, whose coin is drawn ~10% bigger (0.79 whole, 0.69 masked; 152 frames fell to popup),
   so `classify` tries the coin both ways and keeps the better score. Over 11,990 recorded
   throwaway frames only 18 change, all checked by eye: 17 unknown -> home (the 3 refused level
   frames of 12-04, 6 of 12-03 and 11-23, a refused collect of 11-15, and home with coins flying in
   after a collect) and 1 unknown -> scene_view (correct). Two such dataset labels were changed
   from unknown to home (20261108-194331/000228, 20261108-201021/000144). Test:
   `test_home_with_a_cloud_behind_the_coin_is_home` (3 frames now in tests/frames/; fails
   without the disc mask).
   **Live check 2026-12-04 04:00-05:06** (`runs/auto/20261204-040044`, 60 min, cap 0, rollout):
   2 of 4 won (give-ups 3 and 7 cards short), 0 spent, no backs, restarts or dead spots. 1 of
   219 taps refused: at 04:36:00 the level tap worked, and 20 s later, with stage select still
   coming in, home read again and a second level tap was refused (the guard saw stage_select).
   That one is harmless. 4 unknown frames, all in-between frames.
3b. **A card under the streak banner went unread: done 2026-12-04 (not yet run live).** Live
   04:07 (`20261204-040044/040719_943`): the 4♥ at top right sat under the STREAK BONUS
   ribbon, which hides its index corner, so the rank read None and the card was never offered.
   Fix: when the corner rank does not read, `CardReader.read` matches the big middle numeral
   (`CENTRE_BOX`, 13 `centre_*` templates built by `tools/card_templates.py build`), and
   `_best_refit` (board.py) prefers a refit that reads a rank over one that reads nothing
   (`_quality`). Hold-out eval of centre-only reads over all labelled crops: 1,387 right,
   0 wrong. Old and new board reads over 9,959 recorded throwaway board frames: 685 differ, none
   by a card changing rank. 554 are the same card placed a few px off (another refit chosen), the
   rest are 33 distinct cards (97 reads) that read nothing before and now read, all right by eye
   (under the ribbon, or with a coin or "+N" flying over the corner), with the cover lists renumbered.
   Test: `test_card_under_the_streak_banner_reads_from_its_middle_numeral` (fails
   without the centre templates). Full suite 203 passed.
3c. **Puzzle pieces as a tie-break: done 2026-12-04 (not yet run live).** The user asked the
   bot to prefer cards with puzzle pieces, as a tie-break only. Seen in
   `20261204-040044` (04:02): a piece is a tile stuck on a face-down card, and the game
   collects it when that card turns over (10♣ played, the back under it turned to K♠ and its
   orange tile flew into the portrait; the same with Q♠ and A♠). Not when a card is played.
   Reader: the old `piece` objects missed half the tiles and caught table glare, so they are
   left as they were (used only by `_pieces_on`), and `Board.tiles` is new (`_find_tiles`:
   orange H 4-12, yellow H 13-23 only at V 246+ since the glare is H 16-19 at V 227-239; not
   inside bonus, ?, wild or portrait boxes). Each tile's `covered_by` is the face-up or special
   cards touching it, never backs (a back over a tile turns face-up and then covers it as a
   card); a tile still under a back reads with no covers, which credits no move. The bridge
   passes them as `GameState.pieces`, and `GameState.piece_gain(card)` gives (tiles freed,
   tiles lain on). Solvers: among moves within `PIECE_TIE` of the best (0.05 greedy, 0.02
   rollout, about one playout world in 24), the one freeing the most tiles wins
   (`prefer_pieces`). It never beats a clearly better move, and simulated levels have no
   tiles, so the simulator numbers do not change. Known misses: small tile slivers beside a
   card (a 3♠ on an arc board, 2026-11-23) are under the size floor. Tests:
   `test_piece_tile_breaks_a_tie`, `test_piece_tile_never_beats_a_better_move`,
   `test_tile_is_freed_only_by_its_last_card`, `test_rollout_piece_tile_breaks_a_tie`,
   `test_piece_tiles_and_the_cards_on_them`.
   **Live 2026-12-05** (two throwaway runs, 00:57-01:49 `runs/auto/20261205-005717` and
   02:22-03:23 `runs/auto/20261205-022224`, both cap 0, rollout): 14 of 19 won in all. Tiles
   were seen on 4 boards. On level 158 (01:40) all four tiles were found, under 8♣, 3♣, 8♥ and
   4♣, and with 8♥ and 8♣ both open on a 9♦ the bot played the 8♥ (on a tile). One false
   tile: on level 157 (01:27-01:29) a tilted wild card lying on the board, under a 10♣, read as a
   tile, because a tilted wild is not found as a `wild` object and so is not masked out. Harmless
   there (freeing a wild is good anyway), but a tile must not be a wild.
   **Fixed 2026-12-05** (the user's word): the wild was not tilted but upright, with the 10♣
   (later the J♥) over its corner, which breaks the `wild` object's rectangle test. A wild's
   face is pure yellow (H 24-33) around the orange hat and "WILD"; tiles have none. So
   `_find_tiles` drops a tile that is more than 10% pure yellow (`WILD_YELLOW`,
   `MAX_WILD_YELLOW`). Over 158 tile reads in four runs (040044, 005717, 022224, 092022) the
   level 157 wild was 21-22% and every real tile at most 0.3%; only the 11 wild reads
   changed. Test: `test_a_wild_under_a_card_is_not_a_piece_tile` (2 frames, fails without the
   fix). Full suite 216 passed. Also seen, left alone: on the red-carpet board (level 162,
   run 092022) the carpet's gold edge and tassels read as tiles, but no card lies on them, so
   they credit no move.
   The banner fix (3b) was not exercised: no card lay under the ribbon in either
   run (0 cards read from the centre numeral).
3d. **The Epic Mode tutorial: done 2026-12-05 (not yet run live).** Live 00:17 (throwaway,
   `runs/auto/20261205-000012`, level 150, the test run for 3b and 3c): stage select showed "Play
   on Epic Mode to increase your rewards!" with the hand on +, the same tutorial as Mega Mode
   (2026-11-14) with another word. The game ignores PLAY until + is tapped; the `mega_hint`
   anchor did not match "Epic", so PLAY was tapped 8 times and the loop rule stopped the run at
   00:18 (2 of 3 won). Fix: `templates/screens/epic_hint.png` (anchor `epic_hint`, same box), and
   `plus_hint()` in screens.py, used by the orchestrator and by the guard's + rule. Over the 245
   recorded stage frames only the 7 of this tutorial match it. Test:
   `test_mega_tutorial_gets_its_plus_tap` now runs on both frames. The tutorial's next step
   ("Play this round for free" at the raised tier, then - before PLAY) is assumed to work as for
   Mega; unchecked for Epic.
3e. **Post mortem of 2026-12-05 02:22-03:23** (`runs/auto/20261205-022224`, 60 min, cap 0,
   rollout, stopped "60 minutes up"): 5 of 11 won, 0 spent, coins 233,536 -> 227,504, no backs,
   restarts or dead spots. Six of the give-ups were level 159 in a row (02:41-03:07), each with
   the pile empty and 1-3 cards left, a 5,800 wild and +5 draws for 4,600 on offer, both over the
   cap: six entries of 2,300 (13,800) spent on a level a single buy would probably have won.
   This is step 9 (buy or give up by rollout), and a sign that cap 0 costs more than it saves
   on hard levels. All six give-up frames read right. 5 refused taps: 3 runner cards still
   sliding (each played 2 s later) and 2 level taps on home with a reward overlay; all harmless.
   13 unknown frames, all in-between frames. Earlier that night (00:57-01:49,
   `runs/auto/20261205-005717`) 6 of 8 were won before step 4c's scene tutorial stopped it.
4. **The game's loading screen: done 2026-12-05 (not yet run live).** Live 2026-12-04 01:06 (throwaway,
   `runs/auto/20261204-010623`): the run started while the game was loading after being closed.
   The splash (Disney Solitaire logo, characters, version "V. 1.29.2.4126" bottom left, a blue
   spinner bottom right; `runs/screenshots/20261204-loading-splash.png`) read as unknown, so the
   run pressed back at 25 s and 45 s and stopped "still on an unknown screen after 2 backs" at
   74 s. The game was in front throughout and came up on a DOUBLE 1+1 offer about a minute later;
   the backs did no harm, but back on a loading game could leave it. Fix: a `Screen.LOADING`
   (template of the logo, or the spinner) on which the orchestrator only waits, with no back,
   up to a time limit (a few minutes) before treating it as stuck (restart on the throwaway, else
   stop). Collector mode should wait on it too. Test on the saved splash frame.
   Done: anchor `loading_text` (the "© Disney. © Disney/Pixar." line, bottom right) gives
   `Screen.LOADING` (no taps permitted). `Orchestrator.on_loading` waits with no back and keeps the
   watchdog quiet; after `LOADING_LIMIT` (300 s) it restarts the game as stuck (throwaway only;
   elsewhere the refused restart stops the run). Collector mode acts only on screens it knows, so
   it already just waits. Over 12,797 recorded frames only the 6 splash frames of 2026-12-04
   01:06 read as loading. Tests: `test_loading_splash_and_scene_tutorial`,
   `test_the_loading_splash_is_waited_out_without_back`, `test_a_splash_that_never_ends_gets_a_restart`.
4b. **Stage select with an unfilled cost: done 2026-12-05 (not yet run live).** Live 2026-12-04 23:59
   (throwaway, `runs/auto/20261204-235857`): the game showed the stage popup with its text
   unfilled: title "Level" with no number, button TRY AGAIN, and the cost line "cost {0}{1}"
   (`235917_175_refused_play_stage.png`). The guard rightly refused PLAY ("stage cost
   unreadable") 5 times in 17 s, and the run stopped on MAX_REFUSALS. Closing the popup with its
   X (by hand, through the guard) brought it straight back filled in (cost 2,200). Fix: in
   `on_stage`, when the popup shows but its cost does not read (and it is not FREE or a free
   ticket), close it with its X instead of tapping PLAY, at most a few times per level start
   before stopping as now; home's level tap then reopens it. Test on the saved frame (copy it
   into tests/frames/), checking the X is tapped and PLAY is not.
   Done: in `on_stage`, a popup whose cost does not read (and is not a free ticket, and not the
   Mega/Epic tutorial steps, which come first) is closed with its X once it has settled, up to
   `MAX_UNREAD_STAGE_CLOSES` (3) times per level start; after that PLAY is tried and refused as
   before, so a popup that never fills in still stops the run. Tests:
   `test_a_stage_popup_with_its_cost_unfilled_is_closed_not_played`,
   `test_the_unfilled_popup_is_closed_only_a_few_times`.
4c. **The scene tutorial on home: done 2026-12-05 (not yet run live).** Live 2026-12-05 01:48 (throwaway,
   `runs/auto/20261205-005717`, after the level-156 win): home came back dimmed with a bubble
   "Let's bring this scene to life!" and the tutorial hand on the SCENE 5 button
   (`unknown/014825_056.png`, `014926_658.png`). It read as unknown; back did not dismiss it, so
   the run stopped "still on an unknown screen after 2 backs" at 01:49, after 8 levels (6 won,
   2 given up, 0 spent). The user cleared it by hand (the game then moved on to Scene 6), and the
   run restarted at 02:22 (`runs/auto/20261205-022224`). Fix: an anchor on the bubble's text
   (like `mega_hint` / `epic_hint`) and a `Screen.SCENE_HINT` (or a home variant) whose one
   permitted tap is the SCENE button under the hand; the scene view that opens is already handled
   (scene tasks, else close X). Check by hand first what the game shows after that tap, so the
   orchestrator knows the way back to home. Test on the two saved frames (copy them into
   tests/frames/).
   Done: anchor `scene_hint` ("Let's bring this", the bubble is not dimmed) gives
   `Screen.SCENE_HINT`, whose one permitted tap is `scene`: the guard checks it lies in
   `SCENE_BUTTON` (hud.py, bottom left) on orange. `on_scene_hint` taps it once the screen has
   settled. What follows was not seen by the bot (the user did it by hand, and the game moved on
   to Scene 6): the scene view and its task popup are handled already (tasks the stars cover,
   else the X; back on the scene view), but a further tutorial step there would still stop as
   unknown. Over 12,797 recorded frames only the 5 frames of this tutorial match. Tests:
   `test_the_scene_tutorial_gets_its_scene_tap`, `test_scene_is_refused_off_the_tutorial`. Full
   suite after 4, 4b and 4c: 214 passed.
5. **G8, Advisor speed.** Speed up `_find_puzzles` and the card-matching templates, and find out
   whether one settled board read can replace the two identical ones.
6. **G8, other setups.** Python run directly on Windows (not WSL) and displays other than
   1600x900 are untested.
7. **G8, sharing.** A shared dataset/ must leave out the main account's 563 crops
   (crops/20261109-*) and their label rows. You decide what may be shared, including
   tests/frames/ (~0.5 GB, throwaway only) as a separate download.
   **Set up 2026-12-06 (the user: a public portfolio repo on their GitHub, the test data as a
   release zip).** `.gitignore` keeps out runs/, tests/frames/, dataset/, dsbot.toml and the
   venv (what is left is ~1.5 MB). `tools/test_data.py` packs tests/frames/ and dataset/ into
   `dsbot-test-data.zip` (568 MB) with the main account's rows, index entries and crops left
   out (3,153 in all). tests/conftest.py skips, rather than fails, the tests that need data
   that is missing (86 pass and 115 skip with none). A copy holding only the tracked files
   plus the zip passes all 226 tests. README rewritten as the project's front page (how it
   works, results, disclaimer). Published 2026-12-06 as the public repo
   DavelBuilds/solitaire-vision-bot (MIT), with release v1.0 carrying the test-data zip.
8. **Event screens with no X.** The "Chef's Kitchen is open" intro (COOK! button, no X) sat
   untouched for 27 min in the 2026-11-24 Collector run. Collector and Auto need a safe way past it.
   **Auto: done 2026-12-06 (the user's word, after clearing it by hand at 01:35 in the throwaway
   run `runs/auto/20261206-004251`; not yet seen by the bot live).** Anchor `chef_title`
   ("CHEF'S KITCHEN IS OPEN", templates/screens/chef_title.png, cut from
   `unknown/013518_130.png`) with no close X gives `Screen.CHEF_INTRO`, whose one permitted tap
   is `cook`: the guard checks it lies in `COOK_BUTTON` (693-822 x 657-942) on green. The tap
   goes at `COOK_AT` (700, 757), left of the white word (78% green there, 42% at the centre).
   COOK! costs nothing. After it the kitchen shows a dish for about 12 s (read as unknown, under
   UNKNOWN_BACK's 25 s, so no back) and then a rewards screen, already handled. Over all 16,545
   recorded frames only two score even 0.5 on the anchor, both this intro (1.0): this one and
   the main account's 2026-11-24 04:05 Collector frame. Tests: `test_loading_splash_and_scene_tutorial`
   (now also the intro and the kitchen), `test_the_chef_intro_gets_its_cook_tap`,
   `test_cook_is_refused_off_the_chef_intro`. Collector mode still leaves it alone (it would
   need its own option, like `--tap-continue`).
9. **Solver and buying (M7 leftovers).** Use rollouts for the buy-or-give-up decision (most
   give-ups are 1-3 cards short), add a +4 template, and value the daily chase event's run of
   wins when deciding to give up (see *Known limits of the solver and advisor*).
   **Buy or give up by playouts: done 2026-12-05 (the user's word; not yet run live).** Three
   throwaway runs on 12-05 lost 6, 5 and 9 tries in a row on one level (159, 163, 165), each
   1-12 cards short with the pile empty, a 5,800 wild and +5 for 4,600 over the 0 cap: about
   18,000 coins an hour. A win pays back only about 2,600-5,700 (with the entry), so the old
   rule (cost to finish against the payout) never buys at these prices. But a give-up is not
   the end: the level must be won some day, at 2,300 a try. So `RolloutSolver.paid` now weighs
   each buy (a wild, or +N draws) by the chance it finishes the level, from 48 sampled worlds
   (`finish_odds`, `BUY_ROLLOUTS`), against what a give-up costs in replays
   (`replay_cost` = entry / q), and buys the best one worth it (chance x replay cost > price;
   draws also pay for the part-filled streak they reset) that the reserve and cap allow. q is
   `replay_win_rate` 0.4 held as `replay_prior` 8 tries, lowered by each try lost on that level
   this session: q = 0.4 x 8 / (8 + losses). The orchestrator counts losses per level
   (`level_losses`) and passes them in `left_to_spend`. Calibration from every recorded auto
   run: 93 levels (73-165), 54 won at the first try and 116 give-ups in all, so about 0.44 a
   try; later tries were won 27-56% of the time, so losses lower q only slowly. At 0 losses a
   give-up costs about 5,750, so a 5,800 wild is not bought even when it surely finishes; at
   3 losses about 7,900 (a sure wild is bought); at 6 about 10,000 (+5 draws that finish 58%
   are worth 4,600). Every reason is logged, e.g. "a wild for 5,800 finishes 100%, +5 draws for
   4,600 finishes 58%; a give-up costs about 5,750 in replays: give up". With the cap at 0
   nothing is bought; the log then says "... is worth it, but would pass the 0 cap".
   GreedySolver (V1) and `--finishing-wild-only` are unchanged; the Advisor uses V1 unless
   given `--solver rollout`. Simulator, LATE prices, 400 levels each, coins lost per level won
   (entries and buys less payouts): no buying 2,245 (49% won); this rule at 0 losses 2,280
   (55%); at 1 loss 2,450 (64%); at 3 losses 2,606 (67%). The simulator cannot show the gain:
   its levels are all new and won about half the time, so it has no level that keeps beating
   the bot, and buying there is extra spend. Live, the rule only pays on such levels; whether
   it does needs a run with a cap above 0 (the user's call). Losses are counted per session
   only (a new run starts each level at 0). Tests: four `test_rollout_*` buying tests in
   tests/test_solver.py, `test_losses_on_a_level_reach_the_solver`.
   Full suite 221 passed. Still to do in step 9: the chase event's value (reading its arc), and
   a +4 template: no whole +4 was found to cut one from (every 4th card-tap frame of the 13
   throwaway runs since 2026-11-23 scanned for a whole bonus face that does not read: none).
9b. **Rollout ties go to the play that turns more cards over: done 2026-12-06 (not yet run
   live).** Live 00:50 (throwaway, `runs/auto/20261206-004251`, frame `005041_679`): on K♣
   both A♠ (on one back) and Q♦ (alone on two backs) played, and either run cleared A♠, K♦,
   Q♦. It went A♠ first; Q♦ last then showed 2♠ and 9♥ with Q on the waste, so it drew. Q♦
   first would have shown them mid-run and ended on A♠, so the 2♠ would have played. The
   board read was right; the scores were within noise (A♠ 75-91%, Q♦ 78-88% over three
   replays). Playouts see their own sampled hidden cards, so showing a card sooner is worth
   nothing to them (V1 already breaks ties toward earlier reveals). The user would play Q♦
   first but was not sure it is best, and asked for it only if it wins more. So
   `RolloutConfig.reveal_tie` (0.05): among moves scoring within 0.05 of the best, the one
   that alone covers the most face-down cards (`_reveals`) is played; the piece tie-break
   still comes after. Simulator, LATE prices, no buys, the same 6,000 levels and rollout
   seeds with and without: 2,791 won (46.5%) off, 2,838 (47.3%) on; of the levels where they
   differ, 253 won only with it and 206 only without (sign test p about 0.03). Margins 0.03
   and 0.10 did no better on the first 3,000 (1,412 and 1,408 against 1,415 at 0.05 and 1,400
   off). On the replayed frame it now picks Q♦ in 4 of 6 rollout seeds (3 of 6 before). Test:
   `test_rollout_ties_go_to_the_play_that_turns_more_cards_over` (fails with it off). Full suite 222 passed.
9c. **The red carpet hides cards: no buy while its roll shows, and cards in its shade are
   read: done 2026-12-06 (the user's word: "push the fixes").** Throwaway runs on 12-06 lost
   level 172, a red-carpet level, 19 times (03:00 cap 0, 12; 04:33 cap 6,000, 7 before it was
   stopped). At 04:48 and 04:53 the bot bought +5 draws for 4,600, judged 85% and 83% to finish
   the three cards showing, and failed both times: playing them unrolled the carpet onto more
   cards. Cards under the roll (and under a portrait) are not in the state at all, so every
   finish chance counted only what showed; the 03:00 run's "a wild finishes 100%" on 172 was
   wrong the same way (its 0 cap kept it from buying). Run stopped at 05:10 (spent 9,200).
   The user then played the level while it was recorded (`runs/20261206-051240`, 05:12-05:18,
   levels 172 and 173 won) and bought a wild on 172 only once the carpet had fully unrolled.
   Fix: `carpet_rolled` (vision/board.py): on each row with at least 150 carpet-red pixels, look
   just past the last one; an unrolled carpet ends in a gold edge (0.9-1.0 gold there), the roll
   in floor (0.0). Over 1,165 board frames it agrees with a fixed-strip test on all 479 clear
   rolls, and is right where they differ (rolls just off the strip; an unrolled edge inside it).
   `GameState.hidden` = a rolled carpet or a portrait; while true, both solvers' paid buys and
   `--finishing-wild-only` give up ("cards are still hidden"). Free wilds and free draws are
   still used. At the 73 give-ups of 12-03..06, 14 had the roll up and none a portrait.
   The recording also showed a missed play: at 05:13:51, with K♥ on the waste, the A♦ against
   the roll was not seen (its shaded right strip fell outside even the pale mask, so the rescued
   box was 101 px wide, the ♦ cut off, and the suit did not read), and the 4♣ below it read as
   4♠. `_widened` adds card-width boxes keeping the left or right edge, and the rescue pass now
   keeps the best read in each spot (`_quality`) rather than the first. Over 1,193 recorded
   boards, 33 change, all beside the roll: cards newly seen (checked by eye) or ♠ corrected to
   ♣; none lost. Compared with the user's moves over the recording, the Advisor mostly agreed;
   where it did not (5 spots), 200-playout scores put it level or ahead (82% vs 73%, 79 vs 74,
   92 vs 90, 74 vs 76, 22 vs 22), but that is its own measure. The user won both levels by
   buying (a 5,800 wild; two at 19,500 on 173), not by playing differently. Tests:
   `test_carpet_roll_means_cards_are_hidden`, `test_no_buy_while_cards_are_hidden`,
   `test_cards_in_the_carpet_rolls_shade_are_read`. Full suite 232 passed.
10. **Test gaps on throwaway frames.** Main-only cases still lack a throwaway frame: red-carpet
   cards over bonuses, tilted/shaded carpet cards, the same-suit card under a played runner,
   mixed-case "Tap to Continue", the WIN screen with the Play Services banner, and a priced undo.
