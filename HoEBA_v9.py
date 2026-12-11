import random
import time
import sys

import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
    
def normalize(text):
    return text.replace("’", "'")

# ----------- BATTLE LOG (typewriter + Enter pacing) -----------
import builtins   # builtins.input = the REAL input() (skips the debug wrapper)

TYPE_SPEED      = 0.03   # seconds per character, normal battle lines
SUMMARY_SPEED   = 0.005
TRANSFORM_SPEED = 0.09   # seconds per character, transform lines (slower, no Enter)
ENTER_PROMPT    = ""
NEXT_TURN_PROMPT = "\n[Press Enter to proceed to next turn]"

def _drain_stdin():
    """Discard keys pressed while text was typing, so they don't leak into the next input()."""
    try:
        if os.name == "nt":
            import msvcrt
            while msvcrt.kbhit():
                msvcrt.getwch()
        else:
            import termios
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except Exception:
        pass

class _BattleLog:
    """
    One line = typewriter text, then a 'Press Enter' wait.
    The wait is LAZY: it is shown right before the next thing appears, so the
    wording can be 'continue' or 'proceed to next turn' depending on what follows.

      say()            typewriter line, waits for Enter           (type write)
      say(wait=False)  typewriter line, NO Enter                  (transform)
      summary()        queued; printed instantly (no typewriter)  (full info)
      announce()       queued 'X uses "Skill"'; typed on first log (so the target
                       menu can still appear before it)
      flush()          Enter for the last typed line, then prints queued summaries
    Only active inside the battle loop; outside it everything is a plain print.
    """

    def __init__(self):
        self.active    = False
        self.wait      = False
        self.announce  = None
        self.summaries = []
        self.status_buf = []
        self.dirty     = False   # something was typed that still needs an Enter at end of turn

    # -- low level --
    def _write(self, text, speed):
        for ch in text:
            sys.stdout.write(ch)
            sys.stdout.flush()
            if speed:
                time.sleep(speed)
        sys.stdout.write("\n")
        sys.stdout.flush()
        _drain_stdin()


    def _settle(self, boundary=False):
        if self.wait:
            _drain_stdin()
            builtins.input(NEXT_TURN_PROMPT if boundary else ENTER_PROMPT)
            self.wait = False

    def status(self, text, key=None):
        """Status line. Collected for the whole action and shown ONCE (at flush),
        merged into one block; the same target+status twice keeps only the latest."""
        if not self.active:
            print(text)
            return
        if key is not None:
            for i, (k, _) in enumerate(self.status_buf):
                if k == key:
                    self.status_buf[i] = (key, text)
                    return
        self.status_buf.append((key, text))

    def _emit_status(self):
        if self.status_buf:
            lines, self.status_buf = self.status_buf, []
            self._release_announce()
            self._settle()
            for _, ln in lines:
                self._write(ln, TYPE_SPEED)
            self.wait  = True      # Enter between status effects and the summary
            self.dirty = False

    def _release_announce(self):
        if self.announce:
            line, self.announce = self.announce, None
            self._settle()
            self._write(line, TYPE_SPEED)
            self.dirty = True      # 'uses Skill' no longer waits for Enter

    # -- public --
    def say(self, text, speed=None, wait=False, boundary=False):
        if not self.active:
            print(text)
            return
        self._release_announce()
        self._settle(boundary)
        self._write(text, speed if speed is not None else TYPE_SPEED)
        self.dirty = True
        if wait:
            self.wait = True

    def summary(self, text):
        if self.active:
            self.summaries.append(text)
        else:
            print(text)

    def queue_announce(self, text):
        if self.active:
            self.announce = text
        else:
            print(text)

    def flush(self, boundary=False, from_input=False):
        if not self.active:
            return
        self._emit_status()
        # a pending 'uses Skill' stays queued across menus, but must come before summaries
        if self.announce and (self.summaries or not from_input):
            self._release_announce()
        if self.summaries:
            self._settle()
            for line in self.summaries:
                self._write(line, SUMMARY_SPEED)
            self.summaries.clear()
            self.wait  = True      # Enter after the damage summary
            self.dirty = False
        elif boundary or from_input:
            self._settle(boundary)

    def end_action(self):
        """Call when a character's whole turn is over: guarantees one Enter before the next one starts."""
        self.flush()
        if self.dirty:
            self.wait  = True
            self.dirty = False


LOG = _BattleLog()


# REVIVED overcharge. False = reaching max Bullet Stack fires the barrage at once (how your game plays now).
# True = the unit becomes OVERCHARGED and keeps the full stack until it chooses OVERCHARGE BURST after a skill.
BULLET_OVERCHARGE_HOLD = False

def ptype(p):
    """name of a passive, whether it is written as a dict or as plain text"""
    return p.get("type") if isinstance(p, dict) else p


# THE BEST DEFENSE (Coth's passive): every point of damage taken is stored as 1 stack, up to this cap.
BEST_DEFENSE_MAX = 50

def uses_best_defense(c):
    """True when the unit has the 'The Best Defense' passive (any 'Lv.' suffix) or a skill flagged
    "uses_best_defense" in skills.json (set once in choose_team as uses_damage_stack)."""
    if getattr(c, "uses_damage_stack", False):
        return True
    ps = c.passives if isinstance(c.passives, list) else [c.passives]
    for p in ps:
        name = str(ptype(p) or "").replace("_", " ").strip().lower()
        if name.startswith("the best defense"):
            return True
    return False


def type_text(text, speed=None):
    """Battle log line: typewriter + Press Enter. (Plain print outside battle.)"""
    LOG.say(text, speed)


def transform_text(text):
    """Transform line: slower typewriter, NO Enter needed."""
    LOG.flush()   # show any queued damage summary first, so it lands before the transform
    prev = LOG.dirty
    LOG.say(text, TRANSFORM_SPEED, wait=False)
    LOG.dirty = prev          # transform lines never ask for Enter


def _reveal(text, speed=None):
    """Kept for old call sites (dialogue). Same as type_text."""
    LOG.say(text, speed)


def announce_skill(user, skill_name):
    LOG.queue_announce(f'\n{user.name} uses "{skill_name}"')

def menu_text(text=""):
    """Menu / list line: fast typewriter, NO Enter."""
    if LOG.active:
        LOG._settle()
        LOG._write(text, SUMMARY_SPEED)
    else:
        print(text)

def choose_option(title, options):
    """Pick ONE option. options = [(key, label), ...]; returns the chosen key (a string).
    GUI: real buttons (wrapper sets builtins.hoeba_choose). Console: a numbered list."""
    options = [(str(k), str(l)) for k, l in options]
    hook = getattr(builtins, "hoeba_choose", None)
    if hook is not None:
        return hook(title, options)
    menu_text(f"\n  {title}")
    for k, label in options:
        menu_text(f"  {k}. {label}")
    keys = {k.lower(): k for k, _ in options}
    while True:
        pick = input("> ").strip().lower()
        if pick in keys:
            return keys[pick]
        menu_text("  Invalid choice!")


def show_turn_banner(lines):
    """Next turn appears: instant (no typewriter). Waits first if a line is pending."""
    LOG.flush(from_input=True)      # Enter first if something is pending
    LOG.dirty = False               # lines typed before the banner don't need their own end-of-turn Enter
    for line in lines:
        menu_text(line)


def enemy_turn_banner(name):
    LOG.say(f"\n{name} TURN (Enemy)")


def wrap_text(text, width=60, indent="  "):
    words = text.split()
    lines = []
    current = indent

    for word in words:
        if len(current) + len(word) + 1 > width:
            lines.append(current)
            current = indent + word
        else:
            current += ("" if current == indent else " ") + word

    if current != indent:
        lines.append(current)

    return "\n".join(lines)


# ----------- PARTY INVENTORY -----------
party_inventory = {
    "equipment":   {},
    "consumables": {},
    "misc":        {},
    "gold":        0,
    "credit":      0
}

# ----------- IMPORT JSON DEFAULT FORM -----------

def load_json(filename):
    path = os.path.join(DATA_DIR, f"{filename}.json")

    try:
        with open(path, encoding="utf8") as f:
            return json.load(f)
        
    except FileNotFoundError:
        print(f"Missing data file: {path}")
        return {}

    except json.JSONDecodeError as e:
        print(f"Error in {filename}.json:")
        print(e)
        return {}

# filename = load_json("filename")


# -------------------------------------------------

# ═══════════════════════════════════════
# PLAYERS PRESETS
# ═══════════════════════════════════════

player_presets = load_json("characters")

# ═══════════════════════════════════════
# MAIN ITEMS (WEAPONS,ARMORS,ARTIFACT)
# ═══════════════════════════════════════
    
items = load_json("items")
    
# ═══════════════════════════════════════
# MISC ITEMS
# ═══════════════════════════════════════

misc_items = load_json("misc_items")

# ═══════════════════════════════════════
# ENEMIES PRESETS
# ═══════════════════════════════════════

enemy_presets = load_json("enemies")
# Enemy type ; aggressive, berserker, tactical, support

# ═══════════════════════════════════════
# EQUIPMENT PRESETS
# ═══════════════════════════════════════

equipment_presets = load_json("equipment_presets")

# ═══════════════════════════════════════
# SKILLS
# ═══════════════════════════════════════
    
skills = load_json("skills")

# -------------------- TRELLO LINK CHECK --------------------------

import webbrowser
    
trello_urls = load_json("trello_urls")

def open_trello(name):
    url = trello_urls.get(name)
    if url:
        webbrowser.open(url)
        type_text(f"Opening Trello card for {name}...")
    else:
        type_text(f"No Trello card found for {name} yet!")

# --------------------------------------------------------------------

# ----------- DMG TEXT -----------

def dmg_text(name, dmg_info, target):
    total = dmg_info['total']
    hp    = dmg_info['hp']
    stg   = dmg_info['stg']
    sp    = dmg_info.get('sp', 0)

    if total == 0:
        return   # pure buff/debuff skill, nothing to report — status line covers it instead

    text = f"{name} Took {total} total | HP dmg: {hp} | STG dmg: {stg}"
    if sp > 0:
        text += f" | SP dmg: {sp}"
    text += f" | HP: {target.hp}/{target.max_hp} | STG: {target.stg}/{target.max_stg} | SP: {target.sanity}/{target.max_sanity}"

    LOG.summary(text)

# ----------- CLASS -----------

class Character:
    def __init__(self, name, hp, speed, skills, team, stats, items=None):
        self.name = name
        self.max_hp = hp   
        self.hp = hp
        self.speed = speed
        self.base_speed = speed
        self.skills = list(skills)   # FIX: own copy, not the preset's list
        self.team = team.lower()  # กันพัง
        # Character inventory
        self.items = items.copy() if items else {}
        self.max_sanity = 50
        self.sanity = 50
        self.Active_Point = 3
        self.aggro = 1
        self.is_guarding = False
        self.stream_guard_active = False
        self.status = {}
        self.resist = set()
        self.max_ap = 5
        self.ap = 3
        self.ap_turn_counter = 0    
        self.turn_counter = 0
        self.base_skills = skills.copy()
        self.transform_skills = []
        self.is_transformed = False
        self.passives = []
        self.damage_reduction = 1.0
        self.damage_reduction_turn = 0
        self.dr_stack = 0   # ลดดาเมจแบบ flat
        self.dr_max = int(self.max_hp * 0.05)  # 5% ของ HP
        self.force_transform_turn = None
        self.can_counter = False
        self.counter_unlocked = False
        self.counter_active = False
        self.counter_cooldown = 0
        self.force_transform_active = False
        self.pending_counter_attacker = None
        self.stat_mult = {"str": 1.0, "img": 1.0}
        self.stat_mult_turn = 0
        self.in_battle = True
        self.banished_turns = 0
        self.banished_by = None
        self.damage_mult = 1.0
        self.damage_mult_turn = 0
        self.damage_buff = 1.0   # temporary buff from add_damage_buff (kept apart from damage_mult)
        self.max_stg = stats.get("stg", 0)
        self.stg = int(self.max_stg)
        self.stg_broken = False
        self.stun_state = 0
        self.stun_turns = 0   # plain skill stun (e.g. Strike): skips this many of its own turns, stagger bar untouched
        self.stg_broken = False
        self.temp_stats = {}
        self.damage_stack = 0
        self.max_damage_stack = BEST_DEFENSE_MAX
        self.uses_damage_stack = False
        self.bullet_stack = 0
        self.max_bullet_stack = 6
        self.bullet_mode = "normal"
        self.assist_used = False
        self.assist_pending = False
        self.is_ranger_protected = False  # set True if has Ranger passive

        # Panic State
        self.is_panicked = False
        self.panic_turns = 0      # countdown timer
        self.panic_max = 5        # turns before death
        

        self.shield = 0
        self.shield_active = False
        self.shield_to_heal_next_turn = False
        self.immortal_shield = False
        self.immortal_hits = 0
        self.immortal_duration = 0
        self.immortal_owner = None
        self.shield_hit_this_turn = False

        #STGboost
        self.temp_stg_boost = 0       # current boost amount
        self.temp_stg_duration = 0    # turns remaining

        self.stats = stats
        self.item_inventory = {}  # misc items: {name: {"qty": X, "description": "..."}}

        #Currency
        self.gold = 0
        self.credit = 0

        #Equipment
        self.equipment = {"weapon": None, "armor": None, "artifact": None}
        self.equipment_inventory = {}  # items available to equip

        #AI 
        self.ai_profile = "aggressive"  # default

        # enemy_track
        self.skill_history = []
        self.used_skills_this_battle = set()
        self.final_hunt_used = False

        self.corpse_consuming_ready  = False
        self.twisted_sacrifice_used  = False
        self.pending_self_vulnerable = False

        self.slow_start_active = False
        self.sheathed_blade_active = False

        # In Character.__init__:
        self.in_backup = False

        self.stagger_count        = 0     # tracks how many times staggered
        self.overturn_actions     = 0     # remaining extra actions this turn
        self.their_sacrifice_active = False  # unstackable buff flag
        self.roots_used           = False  # once per battle
        self.apertura_used        = False  # once per battle
        self.ellas_sangre_used    = False  # once per battle
        self.massacre_climax_used = False  # once per battle
        self.tu_sentencia_count   = 0     # times Tu Sentencia used
        self.cortes_count         = 0     # times Cortes Extendidos used
        self.players_killed       = 0     # tracks kills for Masacre Final
        self.my_own_judgement     = {}    # {player_name: stack_count}
        self.phase_transformed    = False # tracks if already transformed
        self.masacre_final_used = False
        self.twisted_remains_used = False   # once per battle

    def is_alive(self):
        return self.hp > 0
    
    def take_damage(self, dmg, attacker=None, is_counter=False, ignore_stg=False, is_dot=False):
        stg_dmg = 0
        hp_dmg = 0
        original_dmg = dmg
        raw_dmg = dmg
        
        

        result = dmg

        damage_to_stg = 0 

        if dmg is None:
            return {"hp": 0, "stg": 0, "total": 0, "sp": 0}

        # -------- DODGE (Evasive Swiftness) / BLIND MISS --------
        # a dodged / missed hit does no damage and its on-hit effects (bleed, debuffs) fail (self._evaded)
        if not is_dot and attacker is not None and not is_counter:
            self._evaded = False
            _td = is_tamer(self) and tamer_try_dodge(self, attacker)
            if _td or (has_passive(self, "Evasive_Swiftness_I") and random.random() < 1 / 8):
                if not _td:
                    type_text(f"{self.name} dodged the attack! (Evasive Swiftness)")
                self._evaded = True
                return {"hp": 0, "stg": 0, "total": 0, "sp": 0, "dodged": True}
            nb = len(attacker.status.get("blind", []))
            if nb and random.random() < 0.15 * nb:
                type_text(f"{attacker.name} is Blind! The attack missed {self.name}! ({15 * nb}% miss)")
                self._evaded = True
                return {"hp": 0, "stg": 0, "total": 0, "sp": 0, "missed": True}

        if not is_dot:
            temp = trigger_passive("on_hit", self, attacker, dmg, is_counter)
            if temp is not None:
                result = temp

        dmg = result
            
        
        # -------- GUARD CHECK --------
        if self.is_guarding and not is_dot:   # FIX: bleed ticks no longer use up Guard
            if getattr(self, "blood_shield_active", False):
                dmg = int(dmg * 0.65)
                type_text(f"{self.name} Blood Shield! Damage reduced to {dmg}")
                self.blood_shield_active = False
                tamer_blood_shield_hit(self, attacker)
            elif getattr(self, 'stream_guard_active', False):
                dmg = int(dmg * 0.85)
                type_text(f"{self.name} Stream Guarded! Damage reduced to {dmg}")
                self.stream_guard_active = False
            else:
                dmg = int(dmg * 0.75)
                type_text(f"{self.name} Guarded! Damage reduced to {dmg}")
            self.is_guarding = False

        # -------- VULNERABLE CHECK --------
        if "vulnerable" in self.status:
            mult = max(s["value"] for s in self.status["vulnerable"])   # FIX: strongest one, never added together
            dmg = int(dmg * mult)
            type_text(f"{self.name} is Vulnerable! Damage Taken x{mult}")

        # -------- FRAGILE CHECK --------
        if "fragile" in self.status:
            stacks = len(self.status["fragile"])
            mult = 1 + (0.1 * stacks)
            dmg = int(dmg * mult)
            type_text(f"{self.name} is Fragile! ({stacks} stacks) Damage ×{mult:.1f}")

        # -------- IMMORTAL SHIELD --------
        if hasattr(self, "immortal_shield") and self.immortal_shield and not is_dot:   # FIX: DoT is not an attack

            if self.immortal_hits > 0:   # FIX: every hit is blocked and counted (was: only 1 hit per turn)
                self.immortal_hits -= 1

                type_text(f"{self.name}'s Immortal Shield Blocked the Attack! ({self.immortal_hits} Hits Left)")

                if self.immortal_hits <= 0:
                    self.immortal_shield = False
                    type_text(f"{self.name}'s Immortal Shield Shattered!")

                    # 🔥 stun เฉพาะ "เจ้าของสกิล"
                    if self == self.immortal_owner:
                        self.stun_state = 1
                        type_text(f"{self.name} is Slept due to Shield Break!")


                return {
                    "hp": 0,
                    "stg": 0,
                    "total": 0
                }

        # -------- SHIELD --------
        if self.shield > 0:
            if dmg >= self.shield:
                dmg -= int(self.shield)
                type_text(f"{self.name}'s Shield Broke!")
                self.shield = 0
            else:
                self.shield -= dmg
                type_text(f"{self.name}'s Shield Absorbed {dmg} ({self.shield} left)")
                return {
                    "hp": 0,
                    "stg": 0,
                    "total": 0
                }
        
         
         
        if self.damage_reduction < 1.0 and not is_dot:
            reduced = int(dmg * self.damage_reduction)
            type_text(f"{self.name} Reduces Damage {dmg} → {reduced}")
            dmg = reduced

        # -------- LOOMING DESPAIR II --------
        has_looming = any(
            ptype(p) == "Looming_Despair_II"
            for p in (self.passives if isinstance(self.passives, list) else [])
        )
        if has_looming:
            dmg = int(dmg * 0.75)
        if has_passive(self, "Looming_Despair_I"):      # Beast Tamer: x0.85 (15% reduction)
            dmg = int(dmg * 0.85)
        
        
        # -------- STAGGER --------
        stg_dmg = 0   # ← initialize here

        if self.stg > 0 and not ignore_stg:
            undying = any(
                ptype(p) == "Undying_Resonance"
                for p in (self.passives if isinstance(self.passives, list) else [self.passives])
            )
            has_velvet = any(
            ptype(p) == "A_Dark_Velvet_Suit"
            for p in (self.passives if isinstance(self.passives, list) else [])
            )
            if not undying:
                if dmg >= self.stg:
                    # A Dark Velvet Suit only reduces STG absorbed portion
                    stg_absorbed = self.stg
                    if has_velvet:
                        stg_absorbed = int(self.stg * 0.75)

                    stg_dmg = int(stg_absorbed)
                    dmg -= stg_absorbed
                    self.stg = 0

                    if self.hp - dmg > 0:
                        type_text(f"{self.name}'s Staggered!")
                        self.stg_broken = True
                        self.stun_state = 1
                        self.stagger_count += 1
                        type_text(f"{self.name} is Stunned for 1 Turn!")

                else:
                    stg_dmg_incoming = int(dmg * 0.75) if has_velvet else dmg
                    stg_dmg = int(stg_dmg_incoming)
                    self.stg = int(self.stg - stg_dmg_incoming)
                    dmg = 0
            
         

        hp_dmg = int(max(0, dmg))
        self.hp = max(0, self.hp - hp_dmg)

        # -------- THE BEST DEFENSE: store the damage actually taken (HP + STG), after all reductions --------
        # Hits fully soaked by a Shield / Immortal Shield return earlier, so they store nothing.
        if self.hp > 0 and (hp_dmg + stg_dmg) > 0 and uses_best_defense(self):
            self.damage_stack = min(self.max_damage_stack, self.damage_stack + hp_dmg + stg_dmg)
            type_text(f"{self.name} Stored Damage ({self.damage_stack}/{self.max_damage_stack})")
        # -------- DOT --------
        if is_dot:
            pass 

        if not is_dot and not is_counter:   # FIX: a counter hit must not queue another counter
            self.pending_counter_attacker = attacker


       
        if self.hp == 0:
            self.is_stunned = 0
            self.status.clear()

        # -------- SHEATHED BLADE: AUTO COUNTER --------
        # FIX: STG absorbs hits first, so hp_dmg was 0 on almost every hit and the counter never fired.
        #      Now ANY landed hit (HP or STG damage) triggers it, as long as neZ is still alive.
        if (getattr(self, "sheathed_blade_active", False) and attacker and not is_dot and not is_counter
                and (hp_dmg > 0 or stg_dmg > 0) and self.is_alive()):
            counter_skill_name = "Bisection-Binds Infusion"
            counter_skill_key = normalize(counter_skill_name)

            if counter_skill_key not in skills:
                print(f"[WARN] Counter skill '{counter_skill_name}' not found in skills.json - {self.name} cannot counter.")
            else:
                counter_skill = skills[counter_skill_key].copy()
                counter_skill["sanity_gain"] = 0   # no SP gain on counter
                counter_skill.pop("sanity", None)  # no SP cost either

                counter_dmg = 0
                for stat, scale in counter_skill.get("scale", {}).items():
                    counter_dmg += self.stats.get(stat, 0) * scale
                counter_dmg = int(counter_dmg * total_damage_mult(self))

                type_text(f"{self.name} COUNTER! Uses {counter_skill_name}!")
                dmg_info = attacker.take_damage(counter_dmg, attacker=self, is_dot=False, is_counter=True)   # FIX: no counter-of-counter loop
                dmg_text(attacker.name, dmg_info, attacker)

                # apply Bisection-Binds Infusion effects
                apply_effects(attacker, counter_skill.get("effect"))

        # -------- BEAST TAMER: YOU BLOODY HELL (autocounter, only when he takes the hit) --------
        if (is_tamer(self) and attacker is not None and not is_dot and not is_counter
                and (hp_dmg + stg_dmg) > 0 and self.hp > 0):
            tamer_autocounter(self, attacker)

        # -------- PASSIVE COUNTER (skills.json type "passive_counter", e.g. Twisted Consequence) --------
        # FIX: everything comes from the skill's JSON now: counter_chance, scale, sanity, effect
        if attacker and not is_dot and not is_counter and hp_dmg > 0 and self.is_alive():
            for pc_name in self.skills:
                pc = skills.get(normalize(pc_name))
                if not pc or pc.get("type") != "passive_counter":
                    continue
                if random.random() >= pc.get("counter_chance", 0.333):
                    continue
                type_text(f"{self.name} {pc_name.upper()}!")
                counter_dmg = calculate_damage(self, pc)
                dmg_info_pc = attacker.take_damage(counter_dmg, attacker=self, is_counter=True)
                dmg_text(attacker.name, dmg_info_pc, attacker)
                apply_effects(attacker, pc.get("effect"))
                if pc.get("sanity"):
                    self.use_sanity(pc["sanity"])

        return {
            "hp":    hp_dmg,
            "stg":   stg_dmg,
            "total": hp_dmg + stg_dmg,
            "sp":    0    # ← can be updated later for SP drain attacks
        }
            
    def get_speed(self):
        speed = self.base_speed

        if "bind" in self.status:
            for s in self.status["bind"]:
                speed -= s["value"]   # ❗ ลด speed อย่างเดียว
            
        if "blind" in self.status:           # Blind: hidden Bind 2 per stack (only visible when inspecting Blind)
            speed -= 2 * len(self.status["blind"])

        if "haste" in self.status:          # ← ADD THIS
            for s in self.status["haste"]:
                speed += s["value"]

        # -------- ACCELERATE --------
        if "accelerate" in self.status:
            for s in self.status["accelerate"]:
                speed += s["value"]

        # -------- DECELERATE (new: the opposite of accelerate) --------
        if "decelerate" in self.status:
            for s in self.status["decelerate"]:
                speed -= s["value"]

        return max(0, speed)

        
    def use_sanity(self, amount):
        self.sanity -= amount
    # no clamp — allow negative 

    def resolve_counter(self):
        attacker = self.pending_counter_attacker

        if not attacker:
            return

        if not self.is_alive():   # FIX: a dead unit cannot counter
            return

        if not self.counter_unlocked:
            return

        if not attacker.is_alive():
            return


        counter_dmg = max(1, self.stats.get("str", 0) // 2)

        attacker.take_damage(counter_dmg, attacker=self, is_counter=True)

        type_text(f"{self.name} Countered {attacker.name} with Bisection! | HP: {attacker.hp}/{attacker.max_hp} | STG: {attacker.stg}/{attacker.max_stg}")

        apply_status(attacker, {
            "type": "bleed",
            "value": 1,
            "duration": 2,
            "kind": "dot",
            "stack": 1
        })

        self.pending_counter_attacker = None

    def heal(self, amount):
        self.hp += amount
        if self.hp > self.max_hp:
            self.hp = self.max_hp

    def transform(self, new_skills):
        self.is_transformed = True
        self.skills = new_skills
        transform_text(f"{self.name} Transform")

    def revert_transform(self):
        self.is_transformed = False
        self.skills = self.base_skills
        transform_text(f"{self.name} Returned To Normal State")

    def regen_ap(character):
        if character.team != "player":
            return

        character.ap_turn_counter += 1

        if character.ap_turn_counter % 3 == 0:
            if character.ap < character.max_ap:
                character.ap += 1
                type_text(f"{character.name} Gained 1 AP ({character.ap}/{character.max_ap})")
    
    def add_sanity(self, amount):
        self.sanity += amount
        if self.sanity > self.max_sanity:
            self.sanity = self.max_sanity
    
    def add_bullet_stack(user, targets):
        user.bullet_stack += 3

        if user.bullet_stack > user.max_bullet_stack:
            user.bullet_stack = user.max_bullet_stack

        type_text(f"{user.name} gains Bullet Stack ({user.bullet_stack}/{user.max_bullet_stack})")

        # 🔥 OVERCHARGE ยิงทันที
        if user.bullet_stack >= user.max_bullet_stack and BULLET_OVERCHARGE_HOLD:
            user.bullet_mode = "overcharge"
            type_text(f"{user.name} is OVERCHARGED! (OVERCHARGE BURST is ready after the next skill)")
        elif user.bullet_stack >= user.max_bullet_stack:

            type_text(f"{user.name} 魔弾・終焉連射!")

            for enemy in targets:
                dmg = int(user.stats["img"])
                dmg_info = enemy.take_damage(dmg)
                dmg_text(enemy.name, dmg_info, enemy)

            # reset
            user.bullet_stack = 0
            user.bullet_mode = "normal"
        
def add_stg_boost(character, value, duration):
    character.temp_stg_boost += value
    character.stg = min(character.stg + value, character.max_stg + value)
    character.temp_stg_duration = max(character.temp_stg_duration, duration)
    type_text(f"{character.name} STG +{value} for {duration} turn(s)! ({character.stg}/{character.max_stg + character.temp_stg_boost})")

def update_stg_boost(character):
    if character.temp_stg_duration <= 0:
        return
    character.temp_stg_duration -= 1
    if character.temp_stg_duration == 0:
        character.stg = min(character.stg, character.max_stg)
        character.temp_stg_boost = 0
        type_text(f"{character.name}'s STG boost expired!")


def trigger_bullet_assist(user, targets):
    """ask once (ask_assist), then fire"""
    if not ask_assist(user):
        return
    fire_assist_shot(user, targets)

def fire_assist_shot(user, targets):
    """the Assist Shot itself (no question asked here)"""
    if user.bullet_stack <= 0 or not targets:
        return

    extra = 8
    target = random.choice(targets)

    target.take_damage(extra, attacker=user)
    type_text(f"{user.name} Assist Shot! Deals Extra {extra} Damage(s) to {target.name} | HP: {target.hp}/{target.max_hp} | STG: {target.stg}/{target.max_stg}")

    # 🔥 ใช้ stack
    user.bullet_stack -= 1

    type_text(f"{user.name} Bullet Stack ({user.bullet_stack}/{user.max_bullet_stack})")

    # -------- OVERCHARGE --------
    if user.bullet_mode == "overcharge":

        type_text(f"{user.name} 魔弾・終焉連射!")

        for enemy in targets:
            dmg = int(user.stats["img"])
            dmg_info = enemy.take_damage(dmg, attacker=user)
            dmg_text(enemy.name, dmg_info, enemy)

        user.bullet_stack = 0
        user.bullet_mode = "normal"


def is_img_skill(skill):
    return "scale" in skill and "img" in skill["scale"]

def bullet_explosion(user, targets):
    dmg = int(user.stats["img"] * 1.5)

    type_text(f"{user.name} TRIGGERS BULLET OVERLOAD!")

    for t in targets:
        dmg_info = t.take_damage(dmg, attacker=user)
        dmg_text(t.name, dmg_info, t)

    user.bullet_stack = 0
    user.bullet_mode = "normal"

def safe_input(prompt, valid_range, allow_cancel=False):
    while True:
        choice = input(prompt).strip().lower()

        # allow X to cancel
        if allow_cancel and choice in ["x", "X"]:
            return None

        try:
            choice = int(choice)

            if choice in valid_range:
                return choice

            print("Invalid choice.")

        except ValueError:
            print("Invalid input.")


def has_resist(character, effect_type):
    return effect_type in character.resist



    
def add_stagger(self, value):
    # FIX: the game's stagger bar is stg / max_stg (this used stagger / max_stagger, which nothing reads)
    self.max_stg += value
    self.stg = min(self.stg + value, self.max_stg)
    type_text(f"{self.name} Gains Stagger {value}")

    
def regen_sanity(character, amount=10):
    character.sanity += amount
    if character.sanity > character.max_sanity:
        character.sanity = character.max_sanity

    type_text(f"{character.name} gains +{amount} Sanity ({character.sanity}/{character.max_sanity})")
    check_panic(character)   # FIX: lets Panic end when SP is back to 0 or more


def total_damage_mult(c):
    """permanent damage_mult (e.g. Slow Start) x temporary buff (add_damage_buff)"""
    return c.damage_mult * c.damage_buff

def add_damage_buff(target, multiplier, duration):
    target.damage_buff = multiplier   # FIX: was damage_mult, so the buff ending reset Slow Start to 1.0
    target.damage_mult_turn = duration
    type_text(f"{target.name} Damage x{multiplier} for {duration} turn(s)")

def update_damage_buff(character):
    if character.damage_mult_turn > 0:
        character.damage_mult_turn -= 1

        if character.damage_mult_turn == 0:
            character.damage_buff = 1.0   # FIX: only the buff ends, damage_mult is untouched
            type_text(f"{character.name}'s buff ended")

def add_stat_multiplier(user, stat, multiplier, duration):
    user.stat_mult[stat] = multiplier
    user.stat_mult_turn = max(user.stat_mult_turn, duration)

    type_text(f"{user.name} {stat} x{multiplier} for {duration} turn(s)")
        

def apply_temp_stat_buff(user, buff, show_log=True):
    stat = buff["stat"]
    value = buff["value"]
    duration = buff["duration"]

    if stat not in user.temp_stats:
        user.temp_stats[stat] = {"value": 0, "duration": 0}

    user.temp_stats[stat]["value"] += value
    user.temp_stats[stat]["duration"] = max(
        user.temp_stats[stat]["duration"],
        duration
    )
    if show_log:
        type_text(f"{user.name} gains +{value} {stat} for {duration} turn(s)")



def update_stat_mult(character):
    if character.stat_mult_turn > 0:
        character.stat_mult_turn -= 1

        if character.stat_mult_turn == 0:
            character.stat_mult = {"str": 1.0, "img": 1.0}
            type_text(f"{character.name}'s Stat Buff Ended")

def update_temp_stats(character):
    remove = []

    for stat, data in character.temp_stats.items():
        data["duration"] -= 1

        if data["duration"] <= 0:
            remove.append(stat)

    for stat in remove:
        del character.temp_stats[stat]
        type_text(f"{character.name}'s {stat} Buff Expired")

def get_stat(user, stat):
    base = user.stats.get(stat, 0)

    # 🔥 temp buff
    if stat in user.temp_stats:
        base += user.temp_stats[stat]["value"]

    # 🔥 multiplier
    base *= user.stat_mult.get(stat, 1.0)

    return base 

BANISH_OWN_TURNS = 2   # a removed PARTY member skips exactly this many of ITS OWN turns, then returns

def remove_from_battle(target, remover=None):
    target.in_battle = False
    # +1 because the turn it returns on also counts down once (counted on the unit's own turn slots, not on rounds)
    target.banished_turns = BANISH_OWN_TURNS + 1 if target.team == "player" else 1
    target.banished_by = remover

    type_text(f"{target.name} was removed from battle!" + (f" (back after {BANISH_OWN_TURNS} of its own turns)" if target.team == "player" else ""))

def update_banish_state(character, players, enemies):
    if character.in_battle or character.in_backup:   # FIX: backup units are not banished
        return

    character.banished_turns -= 1

    if character.banished_turns > 0:
        return

    # -------- RETURN LOGIC --------
    character.in_battle = True

    if character.team == "player":
        type_text(f"{character.name} returns to battle!")
    else:
        type_text(f"{character.name} reappears!")

    # optional: heal or reset small HP
    if character.team == "enemy":
        character.hp = max(1, character.hp)

def trigger_passive(event, user, target=None, value=None, is_counter=False):
    if event == "on_attack_hit" and target is not None and getattr(target, "_evaded", False):
        return None   # the hit was dodged / missed: no on-hit passives
    for p in user.passives:
        if isinstance(p, dict):
            p_type = p.get("type", "").replace(" ", "_")       # ← for matching
            p_display = p.get("type", "").replace("_", " ")    # ← for displaying

        if isinstance(p, str):
            if p == "Sealed_Aaku":
                p = {"type": p, "ratio": 0.01}
            elif p == "Soul_Assimilate":
                p = {"type": p, "value": 2}
            else:
                continue
        p_type = p.get("type", "").replace(" ", "_")   # ← add replace

        

        # -------- DAMAGE REDUCTION --------
        if p_type == "Sealed_Aaku":
            if event == "on_attack":
                gain = p.get("value", 3)
                user.dr_stack = min(user.dr_stack + gain, user.dr_max)
                type_text(f"{user.name} DR +{gain} ({user.dr_stack}/{user.dr_max})")
                continue   # FIX: was "return value", which skipped the unit's other passives

            elif event == "on_hit" and value is not None:   # FIX: was  in ("on_hit")  (a text match, not a list)
                if user.dr_stack > 0:
                    value = max(0, value - user.dr_stack)
                    type_text(f"{user.name} reduced damage by {user.dr_stack}")
                continue   # FIX: was "return value"
            
                # -------- HEAL ON KILL --------
        if p_type == "Soul_Assimilate" and event == "on_kill":
            heal = int(p.get("value", 2))   # FIX: flat HP from the JSON "value" (was 1% of max HP)
            user.heal(heal)
            type_text(f"{user.name} Passive +{heal} HP")
    
        # -------- COUNTER ATTACK --------
        elif p_type == "The_Blade_Unable_To_Be_Unsheathed" and event == "on_force_transform_end":   # FIX: name has underscores here
            if user.is_transformed:

                counter_dmg = int(user.stats.get("str", 10) * p.get("ratio", 0.5))

                type_text(f"{user.name} CAN NOW COUNTER!")

                if target:
                    target.take_damage(counter_dmg, attacker=user)

        # -------- DAMAGE REDUCTION --------
        elif p_type == "" and event == "on_hit":
            if value is not None:
                reduction = p.get("value", 0)
                value -= reduction
                type_text(f"{user.name} Reduced Damage by {reduction}")
        elif p_type == "Temporary_Stat_Boost" and event == "on_turn_start":
            apply_temp_stat_buff(user, p)
        elif p_type == "Stat_Multiplier" and event == "on_turn_start":
            add_stat_multiplier(user, p["stat"], p.get("value", 1.0), p.get("duration", 1))

        # -------- BLOODTHIRST DESIRE I --------
        elif p_type == "Bloodthirst_Desire_I" and event == "on_turn_start":
            apply_bloodthirst_turn_start(user)

        elif p_type == "Bloodthirst_Desire_I" and event == "on_player_hit":   # ← was "on_hit"
            apply_bloodthirst_on_hit(user)

        # -------- DESIRE FOR BLOOD --------
        elif p_type == "Desire_for_Blood" and event == "on_attack_hit":
            apply_desire_for_blood(user, target)


        # -------- UNDYING RESONANCE --------
        elif p_type == "Undying_Resonance" and event == "on_turn_start":
            regen = int(user.max_hp * 0.10)
            user.hp = min(user.hp + regen, user.max_hp)
            type_text(f"{user.name} Undying Resonance: +{regen} HP ({int(user.hp)}/{user.max_hp})")

        # -------- PRELUDE TO CORROSION --------
        elif p_type == "Prelude_To_Corrosion" and event == "on_turn_start":
            user.sanity -= 5
            type_text(f"{user.name} Prelude To Corrosion: -5 SP ({user.sanity}/{user.max_sanity})")

        # -------- THE CHAOSBORN --------
        elif p_type == "The_Chaosborn" and event == "on_turn_start":
            current_stacks = len(user.status.get("atkup", []))
            if current_stacks < 3:
                apply_status(user, {"type": "atkup", "value": 1, "duration": 99, "kind": "buff"})
                new_stacks = len(user.status.get("atkup", []))
                boost = new_stacks * 10
                type_text(f"{user.name} The Chaosborn: +1 ATKUP ({new_stacks}/3 stacks) → +{boost}% DMG this turn!")
            else:
                type_text(f"{user.name} The Chaosborn: ATKUP maxed! (3/3 stacks)")  

        # -------- THEIR SACRIFICE (on attack) --------
        elif p_type == "Their_Sacrifice_Active" and event == "on_attack_hit":
            if target is None:
                return
            apply_status(target, {"type": "bleed", "value": 1, "duration": 2, "kind": "dot", "stack": 1})
            # Bind max 4 stacks
            bind_count = len(target.status.get("bind", []))
            if bind_count < 4:
                apply_status(target, {"type": "bind", "value": 1, "duration": 2, "kind": "debuff"})
            type_text(f"{user.name} Their Sacrifice: Bleed 1/2 + Bind ({min(bind_count+1, 4)}/4)!")

        # -------- BEAST TAMER: THE BLEEDER [ADEPT] / BLOOD MANIFESTER --------
        elif p_type == "The_Bleeder_Adept" and event == "on_attack_hit":
            if target is not None:
                apply_status(target, {"type": "bleed", "value": 3, "duration": 3, "kind": "dot", "stack": 3}, silent=True)
                type_text(f"{user.name} The Bleeder: Inflicts Bleed 3/3!")
        elif p_type == "Blood_Manifester" and event == "on_attack_hit":
            user._sang_pending = True

        # -------- SCHWINN: THE BLEEDER / DARKNESS-SEAL --------
        elif p_type == "The_Bleeder" and event == "on_attack_hit":
            if target is not None:
                apply_status(target, {"type": "bleed", "value": 2, "duration": 2, "kind": "dot", "stack": 2}, silent=True)
                type_text(f"{user.name} The Bleeder: Inflicts Bleed 2/2!")
        elif p_type in ("Darkness-Seal_:_Bloodthirst_Desire", "Bloodthirst_Desire_II") and event == "on_attack_hit":
            user._sp_hit_pending = True   # +SP once per attack that lands (flushed at the end of the action)

        # -------- A BLOODY RAPIER OF CORRUPTED NATURE --------
        elif p_type == "A_Bloody_Rapier_of_Corrupted_Nature" and event == "on_attack_hit":
            if target is None:
                return
            apply_status(target, {"type": "bleed", "value": 2, "duration": 1, "kind": "dot", "stack": 1})
            apply_corrupted_nature(target)

        

    if value is None:
        return None

    return max(0, value) if value is not None else None

# ----------- STATUS EFFECTS -----------

# PANIC STATE
def check_panic(character):
    has_prelude = any(
        ptype(p) in ("Prelude_To_Corrosion", "The_Chaosborn")
        for p in (character.passives if isinstance(character.passives, list) else [character.passives])
    )
    if has_prelude:
        return

    # -------- ENTERING PANIC --------
    if character.sanity < 0 and not character.is_panicked:
        character.is_panicked = True
        character.panic_turns = character.panic_max
        type_text(f"⚠ {character.name} is Panicked! Recover SP within {character.panic_turns} turns or DIE!")

    # -------- RECOVERING FROM PANIC --------
    elif character.sanity >= 0 and character.is_panicked:
        character.is_panicked = False
        character.panic_turns = 0
        type_text(f"{character.name} recovered from Panic!")


def tick_panic(character):
    if not character.is_panicked:
        return

    character.panic_turns -= 1

    # -------- WARN --------
    if character.panic_turns > 0:
        type_text(f"⚠ {character.name} is Panicked! {character.panic_turns} turn(s) left before passing out!")
        type_text(f"   Current SP: {character.sanity}/{character.max_sanity}")

    # -------- DEATH --------
    else:
        type_text(f"💀 {character.name} couldn't recover from Panic in time... and PASSED OUT!")
        character.hp = 0
        character.is_panicked = False
        character.panic_turns = 0


def apply_bloodthirst_turn_start(character):
    # ← REMOVE the has_bloodthirst check entirely
    # trigger_passive already guarantees this only runs when passive is present
    character.sanity -= 10
    type_text(f"{character.name} Bloodthirst Desire I: -10 SP ({character.sanity}/{character.max_sanity})")
    check_panic(character)


def apply_bloodthirst_on_hit(character):
    # ← REMOVE the has_bloodthirst check entirely
    character.sanity = min(character.max_sanity, character.sanity + 16)
    type_text(f"{character.name} Bloodthirst Desire I: +16 SP ({character.sanity}/{character.max_sanity})")
    check_panic(character)
    
# ----------- TEAM -----------

def choose_team(presets, team_name):
    team = []
    names = list(presets.keys())
    

    type_text(f"\nChoose {team_name}")

    for i, name in enumerate(names):
        p = presets[name]
        print(f"{i}: {name} (HP:{p['hp']} SPD:{p['speed']} STG:{p.get('stg', 0)})")

    # FIX: no crash on text, no 0 or negative count, no hang if there are no characters
    max_count = min(6, len(names))   # cap at total available characters
    if max_count == 0:
        print("No characters found! Check data/characters.json")
        return team

    while True:
        raw = input("How many (max 6): ").strip()
        if raw.isdigit() and int(raw) >= 1:
            count = min(int(raw), max_count)
            break
        print("Please enter a number of 1 or more!")

    picked = set()                            # ← track picked indices

    for i in range(count):
        while True:
            try:
                idx = int(input(f"Pick {i+1}: "))
                if idx < 0 or idx >= len(names):
                    print(f"Invalid! Pick between 0 and {len(names) - 1}")
                elif idx in picked:
                    print(f"{names[idx]} is already in your party!")
                else:
                    picked.add(idx)
                    break
            except ValueError:
                print("Please enter a number!")

        name = names[idx]
        p = presets[name]

        stats = p.copy()
        stats.pop("hp")
        stats.pop("speed")
        stats.pop("skills")

        char = Character(
            name,
            p["hp"],
            p["speed"],
            p["skills"],
            team_name,
            stats,
            p.get("items", [])
        )
        char.transform_skill = p.get("transform_skill", None)
        char.force_transform_turn = p.get("force_transform_turn", None)
        char.passives = [dict(x) if isinstance(x, dict) else x for x in p.get("passives", [])]   # FIX: own copy
        char.equipment_inventory = {
            name: equipment_presets[name]
            for name in p.get("equipment_inventory", [])
            if name in equipment_presets
        }
        char.gold   = p.get("gold", 0)
        char.credit = p.get("credit", 0)
        char.item_inventory = p.get("item_inventory", {})

        char.uses_damage_stack = False
        for s in char.skills:
            key = normalize(s)
            if key in skills and (skills[key].get("uses_best_defense") or skills[key].get("type") == "damage_shield"):
                char.uses_damage_stack = True
                break

        team.append(char)
    return team



def calculate_damage(user, skill):
    dmg = 0

    if "scale" in skill:
        for stat, scale in skill["scale"].items():
            if stat == "spd":
                dmg += user.speed * scale     
            else:
                dmg += get_stat(user, stat) * scale   # FIX: includes temp stat buffs and stat multipliers

    dmg = int(dmg * total_damage_mult(user))   # FIX: applied ONCE (the else-branch below used to apply it again)      

    if sanguine_count(user):
        dmg = int(dmg * sanguine_mult(user))
    if user.status.get("atkdown"):
        dmg = int(dmg * max(0.1, 1 - 0.1 * len(user.status["atkdown"])))
    if user.status.get("atkup"):
        potency = sum(s["value"] for s in user.status["atkup"])
        boost_percent = potency * 10
        dmg = int(dmg * (1 + 0.1 * potency))
        max_duration = max(s["duration"] for s in user.status["atkup"])

        # only show if NOT from Chaosborn (duration 99 = Chaosborn)
        # or if it's a player (players always show)
        has_chaosborn = any(
            ptype(p) == "The_Chaosborn"
            for p in (user.passives if isinstance(user.passives, list) else [user.passives])
        )
        if not has_chaosborn:
            type_text(f"{user.name} ATKUP: +{boost_percent}% DMG ({dur_text(max_duration)})")

        return dmg


    return dmg

def use_forced_transform(user, targets, allies, skill_name):
    skill = skills[normalize(skill_name)]

    # -------- AOE DAMAGE --------
    transform_text(f"{user.name} unleashes The Sword of Darkness: ███████!")
    for t in targets:
        dmg = calculate_damage(user, skill)
        dmg_info = t.take_damage(dmg, attacker=user)
        dmg_text(t.name, dmg_info, t)

    # -------- TRANSFORM MOVESET --------
    user.transform(skill["new_skills"])
    user.force_transform_active = True

    # -------- SWAP STATUS --------
    if user.slow_start_active:
        # remove Slow Start damage dealt penalty
        user.damage_mult = 1.0
        user.slow_start_active = False
        type_text(f"{user.name} Slow Start: Dagger Stance lifted!")

    # FIX: this block was indented INSIDE "if user.slow_start_active", so when Slow Start was already gone
    #      the Sheathed Blade (auto counter + bleed) never switched on and there was no message at all.
    # keep damage reduction but now under Sheathed Blade
    user.sheathed_blade_active = True
    type_text(f"{user.name} Sheathed Blade activated!")
    type_text(f"{user.name} Every attack now inflicts Bleed and counters every hit!")
    trigger_passive("on_force_transform_end", user)   # REVIVED: fires the Blade passive


def update_shield_to_heal(character):
    if character.shield_to_heal_next_turn:

        if character.shield > 0:
            heal = character.shield
            character.heal(heal)
            type_text(f"{character.name} Converts Shield into {heal} HP! | HP: {character.hp}/{character.max_hp}")

        character.shield = 0
        character.shield_to_heal_next_turn = False

def apply_best_defense_shield(user):
    """Indestructible: turn every stored The Best Defense stack into a Shield of the same size.
    The Shield protects the rest of this turn; at the start of the user's NEXT turn
    update_shield_to_heal() converts what is left of it into HP and destroys it.
    Returns False (nothing happens) when there are no stacks."""
    amount = int(user.damage_stack)
    if amount <= 0:
        return False
    user.shield += amount
    user.shield_active = True
    user.shield_to_heal_next_turn = True
    user.damage_stack = 0
    type_text(f"{user.name} Gains Shield {amount} (spent {amount} The Best Defense stack(s))")
    return True


def try_skill_stun(user, target, skill):
    """skills.json "stun_chance" (0.05 = 5%) / "stun_turns" (default 1): the target skips that many of its next turns."""
    chance = skill.get("stun_chance", 0)
    if not chance or target is None or not target.is_alive():
        return False
    if random.random() >= chance:
        return False
    if has_resist(target, "stun"):
        type_text(f"{target.name} resisted the Stun!")
        return False
    if target.stun_state != 0 or target.stun_turns > 0:
        type_text(f"{target.name} is already Stunned!")
        return False
    turns = max(1, int(skill.get("stun_turns", 1)))
    target.stun_turns = turns
    type_text(f"{target.name} is Stunned for {turns} Turn(s)!")
    return True


def get_bleed_stack(target):
    if "bleed" not in target.status:
        return 0
    return sum(s["value"] for s in target.status["bleed"])

def bleed_explode(character):
    if "bleed" not in character.status:
        return

    stacks = character.status["bleed"]

    total_stack = len(stacks)
    total_damage = sum(s["value"] for s in stacks)

    if total_stack == 0:
        return

    type_text(f"Bleed Explodes ({total_stack} stacks)")

    character.take_damage(
        total_damage,
        attacker=None,
        ignore_stg=True,
        is_dot=True
    )

    type_text(
        f"{character.name} Took {total_damage} Damages from Bleed Explosion | HP: {character.hp}/{character.max_hp}"
    )

def add_damage_reduction(target, multiplier, duration):
    target.damage_reduction = multiplier
    target.damage_reduction_turn = duration 
    
def update_damage_reduction(character):
    if character.damage_reduction_turn > 0:
        character.damage_reduction_turn -= 1

        if character.damage_reduction_turn == 0:
            character.damage_reduction = 1.0
            type_text(f"{character.name}'s damage reduction ended")

def apply_effect(target, eff):
    if eff["type"] == "bind":
        apply_status(target, {"type": "bind", "value": eff["value"], "duration": eff.get("duration", 1), "kind": "debuff"})
        type_text(f"{target.name} got bind {eff['value']} Stack(s)")

    if eff["type"] == "haste":
        apply_status(target, {"type": "haste", "value": eff["value"], "duration": eff.get("duration", 1), "kind": "buff"})
        type_text(f"{target.name} got haste {eff['value']} Stack(s)")

    if eff["type"] == "atkup":
        apply_status(target, {"type": "atkup", "value": eff["value"], "duration": eff.get("duration", 1), "kind": "buff"})
        type_text(f"{target.name} got attack boost {eff['value']} Stack(s)")

def apply_desire_for_blood(attacker, target):
    if target is None:
        return

    had_bleed = bool(target.status.get("bleed"))   # FIX: check BEFORE adding the new bleed

    # -------- BLEED 1/1 ON EVERY HIT --------
    apply_status(target, {"type": "bleed", "value": 1, "duration": 1, "kind": "dot", "stack": 1})
    type_text(f"{attacker.name} Desire for Blood: Inflicts Bleed 1/1!")

    # -------- HP DRAIN IF TARGET ALREADY HAD BLEED --------
    if had_bleed:
        bleed_count = len(target.status["bleed"])
        target.hp = max(0, target.hp - bleed_count)
        if target.hp == 0:   # FIX: same death cleanup as take_damage
            target.is_stunned = 0
            target.status.clear()
        type_text(f"{attacker.name} Desire for Blood: Drains {bleed_count} HP from Bleed Count! ({target.hp}/{target.max_hp})")

def apply_fractured_core(character):
    """Fractured_Core_Damaged_Reflection: 2 Fragile on self for the whole battle. Runs once per unit."""
    if getattr(character, "fractured_core_applied", False):
        return
    if not any(str(ptype(p)).replace(" ", "_") == "Fractured_Core_Damaged_Reflection" for p in character.passives):
        return
    character.fractured_core_applied = True
    apply_status(character, {"type": "fragile", "value": 1, "duration": 9999, "kind": "debuff", "stack": 2, "keep_duration": True}, silent=True)
    type_text(f"{character.name} Fractured Core, Damaged Reflection: 2 Fragile applied to self for this battle!")

def apply_corrupted_nature(target):
    current = len(target.status.get("corrupted_nature", []))
    if current >= 3:
        type_text(f"{target.name} Corrupted Nature maxed! (3/3)")
        return
    target.status.setdefault("corrupted_nature", []).append({"value": 1, "duration": 9999, "kind": "special"})
    apply_status_batch(target, [
        {"type": "fragile", "value": 1, "duration": 9999, "kind": "debuff", "stack": 1, "keep_duration": True},
        {"type": "bind",    "value": 1, "duration": 9999, "kind": "debuff", "stack": 1, "keep_duration": True}
    ])
    new_count = len(target.status["corrupted_nature"])
    type_text(f"{target.name} Corrupted Nature: {new_count}/3 stacks!")

# ----------- PLAYER TURN -----------

# ----------- RETREAT / BACKUP -----------
MAX_BACKUP_TURNS = 5      # a retreated member is forced back into battle on their 5th backup turn


def redeploy_character(c, forced=False):
    c.in_backup  = False
    c.in_battle  = True
    c.backup_turns = 0
    c.stg = int(c.max_stg * 0.80)
    c.ap  = min(c.ap + 1, c.max_ap)
    if c not in players:
        players.append(c)
    if c in backup_party:
        backup_party.remove(c)
    if forced:
        type_text(f"{c.name} can't stay in backup any longer and is forced back into battle! STG: {c.stg}/{c.max_stg} | AP: {c.ap}/{c.max_ap}")
    else:
        type_text(f"{c.name} redeployed! STG: {c.stg}/{c.max_stg} | AP: {c.ap}/{c.max_ap}")


def swap_places(incoming, outgoing):
    """A backup member (on their own turn) swaps places with someone on the field."""
    outgoing.in_backup    = True
    outgoing.in_battle    = False
    outgoing.backup_turns = 0
    outgoing.just_swapped_round = battle_round     # skip its backup prompt for the rest of this round
    backup_party.append(outgoing)
    if outgoing in players:
        players.remove(outgoing)
    type_text(f"{outgoing.name} retreats from battle!")
    type_text(f"{incoming.name} swaps places with {outgoing.name}!")
    redeploy_character(incoming)


def retreat_character(character):
    """Returns True if the character left the field (turn ends), False if they stay."""
    active     = [p for p in players if p.is_alive() and p.in_battle]
    candidates = [b for b in backup_party if b.is_alive()]
    can_solo   = len(active) >= 2          # somebody else stays -> a plain retreat is allowed

    if not candidates and not can_solo:
        menu_text("\n  You're the last one in battle. At least 1 member must stay!")
        return False

    opts = []
    for n, b in enumerate(candidates, 1):
        opts.append((str(n), f"Swap with {b.name} [BACKUP] | HP: {b.hp}/{b.max_hp} | SP: {b.sanity}/{b.max_sanity}"))
    if can_solo:
        opts.append(("n", "Retreat only (nobody takes my place)"))
    opts.append(("0", "Cancel - stay in battle"))

    pick = choose_option("Retreat?", opts)
    if pick == "0":
        return False
    replacement = candidates[int(pick) - 1] if pick.isdigit() else None

    character.in_backup    = True
    character.in_battle    = False
    character.backup_turns = 0
    backup_party.append(character)
    if character in players:
        players.remove(character)
    type_text(f"{character.name} retreats from battle!")

    if replacement:
        type_text(f"{replacement.name} takes {character.name}'s place!")
        redeploy_character(replacement)
    return True


def player_turn(character, targets, allies, resumed=False):

    if not resumed:                       # a loaded save already had this turn's start effects applied
        character.turn_counter += 1
    turn_start_done = resumed

    while True:
    
        # -------- BLOODTHIRST TURN START --------
        # FIX: turn-start passives run only ONCE per turn (they re-ran every time the menu looped)
        if not turn_start_done:
            turn_start_done = True
            trigger_passive("on_turn_start", character)

        # -------- PANIC CHECK --------
        if character.is_panicked:
            tick_panic(character)
            if not character.is_alive():
                return
            type_text(f"{character.name} is Panicked! Cannot act!")
            return

        show_turn_banner([
            f"\n{character.name} TURN",
            f"HP: {character.hp}/{character.max_hp} | STG: {character.stg}/{character.max_stg}",
            f"AP: {character.ap}/{character.max_ap} | Sanity: {character.sanity}/{character.max_sanity}",
        ])

        if (
            character.force_transform_turn is not None
            and character.turn_counter == character.force_transform_turn
            and not character.is_transformed
        ):

            transform_text("Slow Start: Dagger Stance Passive Activated")
            transform_text("Incomplete_Seal_Release:_███████")

            if character.transform_skill:
                use_forced_transform(character, targets, allies, character.transform_skill)
                return

        has_stream_guard = any(
            p.get("type", "").replace(" ", "_") == "Aqua_Magical_Arts_:_Stream_Guard"
            for p in character.passives
        )
        guard_label = "Stream Guard" if has_stream_guard else "Guard"

        menu_text("1. Attack")
        menu_text(f"2. {guard_label}")
        menu_text("3. Focus")
        menu_text("4. Use Item")
        menu_text("5. Check")
        menu_text("6. Retreat")
        menu_text("7. Escape (end the game)")

        choice = safe_input("Choose action: ", range(1, 8))   # 7 = Escape (revived). Saving is only in the main menu (before the fight)
        check_used = False

        if choice == 1:
            result = use_skill(character, targets, allies)   # ← no AP check here

            if result == "fail":
                continue

            # REVIVED ask_assist: ONE Assist Shot chance, right after the skill is used
            if character.is_alive():
                assist_targets = get_targets(targets)
                if assist_targets and ask_assist(character):
                    fire_assist_shot(character, assist_targets)

            return

        elif choice == 2:
            if has_stream_guard:
                character.is_guarding = True
                character.stream_guard_active = True
                character.sanity = min(character.sanity + 5, character.max_sanity)
                character.ap = min(character.ap + 1, character.max_ap)
                type_text(f"{character.name} uses Stream Guard! +5 SP, +1 AP, 15% damage reduction next hit")
            else:
                character.is_guarding = True
                type_text(f"{character.name} is guarding!")

        elif choice == 3:
            ap_before  = character.ap
            san_before = character.sanity

            character.ap = min(character.ap + 1, character.max_ap)
            character.add_sanity(10)

            got_ap  = character.ap - ap_before
            got_san = character.sanity - san_before
            type_text(f'{character.name} uses "Focus"!')
            type_text(f"{character.name} recovered {got_ap} AP and {got_san} Sanity!")
            return

        elif choice == 4:
            result = use_item(character)
            if result == "fail":
                continue
            return

        elif choice == 5:
            result = check_screen(targets, allies, character)

            if result == "viewed":      # an ENEMY was checked: costs 1 AP and ends the turn
                return
            continue                    # cancelled / checked a party member: free, turn goes on

        elif choice == 6:
            if retreat_character(character):
                return
            continue

        elif choice == 7:   # REVIVED: the main loop already knew what to do with "escape"
            confirm = input("Escape and END THE GAME? (y/n): ").strip().lower()
            if confirm == "y":
                return "escape"
            else:
                continue

        return None
    
    
    
def check_screen(targets, allies, character=None):
    while True:
        menu_text("\n─── CHECK ───")

        all_units = []

        menu_text("\n  [Enemies]")
        for i, e in enumerate(targets, 1):
            tag = " [Protected]" if getattr(e, 'is_ranger_protected', False) else ""
            menu_text(f"  {i}. {e.name}{tag} | HP: {e.hp}/{e.max_hp} | STG: {e.stg}/{e.max_stg}")
            all_units.append(("enemy", e))

        menu_text("\n  [Allies]")
        for i, a in enumerate(allies, len(targets) + 1):
            menu_text(f"  {i}. {a.name} | HP: {a.hp}/{a.max_hp} | STG: {a.stg}/{a.max_stg}")
            all_units.append(("ally", a))

        # -------- BACKUP PARTY --------
        if backup_party:
            menu_text("\n  [Backup]")
            for i, b in enumerate(backup_party, len(targets) + len(allies) + 1):
                menu_text(f"  {i}. {b.name} [BACKUP] | HP: {b.hp}/{b.max_hp} | SP: {b.sanity}/{b.max_sanity}")
                all_units.append(("backup", b))

        menu_text("\n  0. Back")

        choice = input("\n> ").strip()

        if choice == "0":
            return "cancelled"

        if not choice.isdigit() or int(choice) < 1 or int(choice) > len(all_units):
            menu_text("Invalid choice!")
            continue

        kind, unit = all_units[int(choice) - 1]

        if kind != "enemy":             # party / backup: free, does NOT end the turn
            check_unit(unit)
            return "free"

        if character is not None:       # enemy: costs 1 AP and ends the turn
            if character.ap <= 0:
                menu_text("Not Enough AP")
                continue
            character.ap -= 1
        check_unit(unit)
        type_text(f"You've checked {unit.name} for this turn.")
        return "viewed"

def dur_text(d):
    """Permanent effects (duration 99 / 9999 ...) are shown as INFINITY."""
    return "INFINITY" if d >= 99 else f"{d} Turn(s) left"


def check_unit(unit):
    while True:
        w = max(30, len(unit.name) + 4)          # frame grows with the name
        menu_text(f"\n╔{'═' * w}╗")
        menu_text(f"  {unit.name}")
        menu_text(f"╚{'═' * w}╝")

        # -------- MAIN STATS --------
        menu_text(f"\n  [Main Stats]")
        menu_text(f"  HP     : {unit.hp}/{unit.max_hp}")
        menu_text(f"  STG    : {unit.stg}/{unit.max_stg}")
        menu_text(f"  SAN    : {unit.sanity}/{unit.max_sanity}")
        menu_text(f"  STR    : {unit.stats.get('str', 0)}")
        menu_text(f"  IMG    : {unit.stats.get('img', 0)}")
        _sp = unit.get_speed()                       # FIX: show the REAL speed (Bind / Haste / Accelerate included)
        menu_text(f"  SPD    : {_sp}" + (f"  (base {unit.base_speed})" if _sp != unit.base_speed else ""))
        if uses_best_defense(unit):
            menu_text(f"  B.DEF  : {unit.damage_stack}/{unit.max_damage_stack}  (The Best Defense stacks)")

        # -------- STATUS EFFECTS --------
        if unit.status:
            menu_text(f"\n  [Status Effects]")
            for status_name, stacks in unit.status.items():
                total = sum(s["value"] for s in stacks)
                max_dur = max(s["duration"] for s in stacks)
                display = status_name.replace("_", " ").title()
                menu_text(f"  - {display} | Potency: {total} | {dur_text(max_dur)}")
        else:
            menu_text(f"\n  [Status Effects]")
            menu_text(f"  None.")

        # -------- PASSIVES --------
        if unit.passives:
            menu_text(f"\n  [Passives]")
            if isinstance(unit.passives, list):
                for p in unit.passives:
                    if isinstance(p, dict):
                        menu_text(f"  - {p.get('type', '???').replace('_', ' ')}")
            elif isinstance(unit.passives, dict):
                menu_text(f"  - {unit.passives.get('type', '???').replace('_', ' ')}")
        else:
            menu_text(f"\n  [Passives]")
            menu_text(f"  None.")

        # -------- SKILLS --------
        menu_text(f"\n  [Skills]")
        for s in unit.skills:
            key = normalize(s)
            if key in skills:
                skill = skills[key]
                cost = skill.get("sanity", 0)
                gain = skill.get("sanity_gain", 0)
                san_display = f"+{gain}" if gain else f"-{cost}"
                ap_cost = skill.get("ap_cost", 1)
                stype = skill.get("type", "???").upper()
                menu_text(f"  - {s} 「SAN: {san_display}」「ACT: -{ap_cost}」「{stype}」")
            else:
                menu_text(f"  - {s} (no data)")

        # menu_text(f"\n  I. Inspect a skill or status")   # TEMP DISABLED
        menu_text(f"\n  T. Open in Trello")    # ← move print here
        menu_text(f"  0. Back")

        choice = input("\n> ").strip().upper()

        if choice == "0":
            return
        # elif choice == "I":                  # TEMP DISABLED
        #     check_inspect(unit)
        elif choice == "T":             # ← move elif here
            open_trello(unit.name)
        else:
            menu_text("Invalid choice!")


def check_inspect(unit):
    # build inspectable list
    all_items = []

    for s in unit.skills:
        all_items.append(("skill", s))

    for status_name in unit.status:
        all_items.append(("status", status_name))

    # -------- ADD PASSIVES --------
    if isinstance(unit.passives, list):
        for p in unit.passives:
            if isinstance(p, dict):
                all_items.append(("passive", p.get("type", "???")))
    elif isinstance(unit.passives, dict):
        all_items.append(("passive", unit.passives.get("type", "???")))

    if not all_items:
        print("  Nothing to inspect!")
        input("\n  (Press Enter to go back)")
        return

    print(f"\n─── INSPECT ───")
    for i, (kind, name) in enumerate(all_items, 1):
        tag = {"skill": "[SKILL]", "status": "[STATUS]", "passive": "[PASSIVE]"}[kind]
        print(f"  {i}. {tag} {name.replace('_', ' ')}")


    print("  0. Back")
    idx = input("\n> ").strip()

    if idx == "0":
        return

    if not idx.isdigit() or int(idx) < 1 or int(idx) > len(all_items):
        print("Invalid choice!")
        return

    kind, name = all_items[int(idx) - 1]

    if kind == "skill":
        inspect_skill_inline(name)

    elif kind == "status":

        display = name.replace("_", " ").title()
        stacks = unit.status[name]
        total = sum(s["value"] for s in stacks)
        max_dur = max(s["duration"] for s in stacks)
        dot_kind = stacks[0].get("kind", "debuff")

        print(f"\n─── {display} ───")
        print(f"  Type     : {dot_kind.upper()}")
        print(f"  Potency  : {total}")
        print(f"  Duration : {dur_text(max_dur)}")

        # descriptions for known statuses
        status_descriptions = {
            "bleed":          "Deals damage each turn based on potency.",
            "bind":           "Reduces speed by potency value.",
            "haste":          "Increases speed by potency value.",
            "accelerate":     "Increases speed by potency value. Lasts its full duration (not cut to 1 turn).",
            "decelerate":     "Reduces speed by potency value. Lasts its full duration (not cut to 1 turn).",
            "vulnerable":     "Incoming damage is multiplied by potency.",
            "fragile": "Increases damage taken by +10% per stack. Default duration 1 turn.",
            "atkup":          "Outgoing damage increased by 10% per potency.",
            "sanity_drain":   "Drains SP each turn based on potency.",
            "desire_acceleration": "Drains -2 SP per turn but grants Haste and ATKUP.",
            "venti_blessing": "Grants Haste and STG boost while active.",
            "sanguine":       "Sanguine Essence: every 5 stacks = +5% damage dealt (max 30 stacks). Spent by certain skills.",
            "atkdown":        "-10% damage dealt per stack.",
            "blind":          "Each stack: hidden Bind 2 (speed -2) and +15% chance that this unit's attacks miss. Max 6 stacks. Expires at the end of the turn.",
        }

        desc = status_descriptions.get(name, "No description available.")
        print(f"\n  [Effect]")
        print(wrap_text(desc, width=60))

    elif kind == "passive":
        display = name.replace("_", " ")
        print(f"\n─── {display} ───")

        passive_descriptions = {
            "Slow Start: Dagger Stance":        "Reduces damage dealt and received by 25% until The Sword of Darkness activates on turn 4.",
            "The Blade Unable To Be Unsheathed":"After transformation, every attack inflicts Bleed and counters every hit with Bisection-Binds Infusion.",
            "Bloodthirst Desire I":             "Drains -10 SP at the start of each turn. Recovers +16 SP on a successful hit. SP dropping below 0 triggers Panic.",
            "Aqua Magical Arts : Stream Guard": "Replaces Guard with Stream Guard — grants 15% damage reduction, +5 SP and +1 AP.",
            "Ranger":                           "Cannot be targeted while other enemies are alive.",
            "The Best Defense":                 "Every point of damage taken is stored as a stack (max 50). Indestructible turns the stacks into a Shield, Charged Obliterate spends them as bonus damage.",
            "Yearning Thirst":                  "For the whole battle: STG +10 and Max SAN +10.",
            "Night Hunt":                       "For the whole battle: STR and IMG +2.",
            "Night Hunt : Alpha":               "For the whole battle: STG +5, STR / IMG / SPD +2.",
            "Fractured Core Damaged Reflection":"Takes the Reflection form: 2 Fragile on self for the whole battle, and the new moveset replaces the Statue's skills and passives.",
            "The Alpha":                        "Cosmetic (lore only).",
            "The Beast Tamer":                  "Summoned Scarlet Wolves / Alpha Scarlet Wolves get HP, STG, STR/IMG buffs and stronger skills while he is in the battle.",
            "Blood Manifester":                 "Every attack gains 2 Sanguine Essence.",
            "The Bleeder Adept":                "Every attack inflicts Bleed 3/3. At the end of its turn it heals HP (% of max) equal to the bleed potency applied that turn.",
            "Hot-Blooded":                      "SP >= 55: gain 2 ATKUP every turn.",
            "Hidden Regret":                    "SP <= 20: gain 1 ATKDOWN for 3 turns.",
            "Looming Despair I":                "Takes x0.85 damage.",
            "The Hunt of Blood Red Night":      "After summoning a wolf, unlocks extra skills (while a wolf lives).",
            "The Bleeder":                      "Every attack inflicts Bleed 2/2. At the end of its turn it heals HP equal to the bleed potency it applied that turn.",
            "Darkness-Seal : Bloodthirst Desire": "Whole battle: -8 SP at the start of each turn, +12 SP when an attack lands. STR +2, IMG +1.",
            "Bloodthirst Desire II":            "Whole battle: -12 SP at the start of each turn, +18 SP when an attack lands. STR +3, IMG +2.",
            "Schwinn Yearning Thirst":          "At HP <= 50% the attack pattern changes (Berserk Stage).",
            "Evasive Swiftness I":              "1/8 chance to dodge an incoming attack (single or AoE). Bleed and debuffs cannot be dodged.",
            "The Escaped Mercenary The Cold Blood Murderer": "Cosmetic (lore only).",
            "Overturn I":                       "Can act twice in one turn.",
            "Pseudo Chaos Corruption":          "Cosmetic (lore only).",
            "His Portrait and Reflection":      "Cosmetic (lore only).",
        }

        desc = passive_descriptions.get(name) or passive_descriptions.get(str(name).replace("_", " "), "No description available.")
        print(f"\n  [Effect]")
        print(wrap_text(desc, width=60))
        
    input("\n  (Press Enter to go back)")
   


        
# ----------- SKILL -----------

def update_status(character):
    new_status = {}
    pending_status_adds = []

    for t, stacks in list(character.status.items()):   # ← ONLY this loop

        new_stacks = []
        total_damage = 0
        stack_count = 0
        total_san_drain = 0

        for s in stacks:
            if s.pop("fresh", False):           # applied since the last tick: survives this one
                new_stacks.append(s)
                continue

            s["duration"] -= 1
            kind = s.get("kind", "debuff")

            if kind == "dot":
                if t == "sanity_drain":
                    total_san_drain += s["value"]
                else:
                    total_damage += s["value"]
                    stack_count += 1

            elif kind == "special" and t == "desire_acceleration":
                character.sanity -= 2 * s["value"]
                check_panic(character)

            if s["duration"] > 0:
                new_stacks.append(s)

        # -------- APPLY SANITY DRAIN ONCE --------
        if total_san_drain > 0:
            character.sanity -= total_san_drain
            type_text(f"{character.name} Sanity Drain! -{total_san_drain} SP ({character.sanity}/{character.max_sanity})")
            check_panic(character)

        if total_damage > 0:
            character.take_damage(total_damage, attacker=None, ignore_stg=True, is_dot=True)
            type_text(f"{character.name} Tooks {total_damage} Damage(s) from {t} | HP: {character.hp}/{character.max_hp}")

        # -------- DESIRE ACCELERATION GRANTS HASTE + ATKUP --------
        if t == "desire_acceleration" and new_stacks:
            potency = sum(s["value"] for s in new_stacks)
            pending_status_adds.append(("haste", potency))    # ← queue instead of apply now
            pending_status_adds.append(("atkup", potency))
            type_text(f"{character.name} Desire Acceleration: -{2*potency} SP, Haste +{potency}, ATKUP +{potency}")

        # -------- VENTI BLESSING GRANTS HASTE + STG --------
        if t == "venti_blessing" and new_stacks:
            potency = sum(s["value"] for s in new_stacks)
            pending_status_adds.append(("haste", potency * 2))   # 2 Haste per potency
            character.stg = min(character.stg + (5 * potency), character.max_stg + (5 * potency))
            type_text(f"{character.name} Venti Blessing: Haste +{potency*2}, STG +{5*potency}")

        if new_stacks:
            new_status[t] = new_stacks
        else:
            display_name = t.replace("_", " ").title()
            type_text(f"{character.name} No Longer {display_name}")

    character.status = new_status

    # -------- APPLY QUEUED STATUS ADDITIONS SAFELY --------
    for status_type, value in pending_status_adds:
        apply_status(character, {"type": status_type, "value": value, "duration": 1, "kind": "buff"}, fresh=False)
    


# ----------- STATUS DURATION RULE -----------
# Every normal status (Bind, Haste, Fragile, ATKUP, Vulnerable ...) lasts exactly 1 turn.
# Exceptions (they keep the duration their source gives):
#   - DOT statuses (kind "dot": Bleed, Sanity Drain ...) and "special" mechanics (kind "special")
#   - names listed in KEEP_DURATION_TYPES (boss / bot special statuses)
#   - BUFFS an enemy puts on itself (boss / bot self-buffs, e.g. Their Sacrifice, Chaosborn)
#   - any effect dict carrying "keep_duration": True
KEEP_DURATION_TYPES = {"atkdown", "bleed", "sanity_drain", "corrupted_nature", "desire_acceleration", "venti_blessing",
                       "accelerate", "decelerate"}   # accelerate / decelerate = the long-lasting speed statuses


def status_duration(target, t, effect):
    """Returns (duration, fresh).  fresh=True marks a 1-turn status: it skips the NEXT
    update_status tick, so it is still active when the next round's turn order is sorted
    and when that round is played, then disappears the tick after."""
    kind = effect.get("kind", "debuff")
    if effect.get("keep_duration") or kind in ("dot", "special") or t in KEEP_DURATION_TYPES:
        return effect["duration"], False
    if getattr(target, "team", "player") != "player" and kind == "buff":
        return effect["duration"], False
    return 1, True


def apply_status(target, effect, silent=False, fresh=True):
    t = effect["type"]

    # a dodged / missed hit: its bleed and debuffs fail
    if getattr(target, "_evaded", False) and effect.get("kind", "debuff") in ("debuff", "dot"):
        return 0

    # FIX: "vulnerable" uses the JSON value as a damage multiplier (1.2 = x1.2) and does NOT stack:
    #      one entry only, a new hit keeps the strongest value and the longest duration
    if t == "vulnerable":
        v = float(effect.get("value", 1.2))
        vdur, vfresh = status_duration(target, t, effect)
        vfresh = vfresh and fresh
        if target.status.get("vulnerable"):
            cur = target.status["vulnerable"][0]
            cur["value"] = max(cur["value"], v)
            cur["duration"] = max(cur["duration"], vdur)
            if vfresh:
                cur["fresh"] = True
        else:
            target.status["vulnerable"] = [{"value": v, "duration": vdur, "kind": effect.get("kind", "debuff"), **({"fresh": True} if vfresh else {})}]
        if not silent:
            LOG.status(f"{target.name} got vulnerable x{target.status['vulnerable'][0]['value']}")
        return 1

    # REVIVED: add_stagger can now be used from JSON:  {"type": "stagger", "value": 10}
    if t == "stagger":
        add_stagger(target, int(effect.get("value", 0)))
        return 1
    stack = effect.get("stack", effect.get("value", 1))
    stack = max(1, int(round(stack)))   # guard against non-integer 'value' (e.g. 1.2x multipliers) crashing range()

    if t in ("blind", "sanguine"):                     # Blind: max 6 stacks, Sanguine Essence: max 30
        stack = min(stack, (BLIND_MAX if t == "blind" else SANGUINE_MAX) - len(target.status.get(t, [])))
        if stack <= 0:
            return 0
    if t == "bleed" and BLEED_SRC is not None and getattr(target, "team", None) != BLEED_SRC.team:
        BLEED_SRC.bleed_applied = getattr(BLEED_SRC, "bleed_applied", 0) + stack   # The Bleeder heal bookkeeping

    if t not in target.status:
        target.status[t] = []

    duration, is_fresh = status_duration(target, t, effect)
    is_fresh = is_fresh and fresh

    for _ in range(stack):
        target.status[t].append({
            "value": 1,
            "duration": duration,
            "kind": effect.get("kind", "debuff"),
            **({"fresh": True} if is_fresh else {})
        })

    # -------- SUPPRESS STACK TEXT FOR CERTAIN TYPES --------
    silent_types = {"sanity_drain"}                          # ← add types to silence here
    if not silent and t not in silent_types:
        total_stack = len(target.status[t])
        LOG.status(f"{target.name} got {t} {total_stack} Stack(s)", key=(target.name, t))

    return stack


def apply_status_batch(target, effects):
    """Apply multiple status effects to target in ONE combined log line instead of one
    line per effect, e.g. 'Dude got Bleed 1, Bind 1 Stack(s)'. Accepts a single effect
    dict or a list of effect dicts — same shape as skill['effect'] in skills.json."""
    if not effects:
        return
    if isinstance(effects, dict):
        effects = [effects]

    silent_types = {"sanity_drain"}
    parts = []
    for effect in effects:
        added = apply_status(target, effect, silent=True)
        t = effect["type"]
        if t not in silent_types and added:
            parts.append(f"{t.capitalize()} {added}")

    if parts:
        LOG.status(f"{target.name} got {', '.join(parts)} Stack(s)", key=(target.name, tuple(e.get("type") for e in effects)))


# ----------- DIALOGUE (line + its own typing speed) -----------
# speed = seconds per character (bigger = slower). Add new lines here, then call say("key").
DIALOGUE = {
    "apertura_opening": {"line": "A sweet opening for the massacre...",      "speed": 0.06},
    "ellas_sangre":     {"line": "I'll always remember their sacrifice...",   "speed": 0.08},
    "cortes_not_yet":   {"line": "Heh...not yet!",                            "speed": 0.03},
}


def say(key, speed=None, speaker=None):
    """Dialogue. GUI: a pop-up bubble (own layer, does not touch the buttons / cards).
    Console: types ONLY the line at its own speed.
    `key` is a DIALOGUE key; an unknown key is typed as a raw line."""
    entry = DIALOGUE.get(key)
    if entry is None:
        entry = {"line": key, "speed": TYPE_SPEED}
    spd = speed if speed is not None else entry.get("speed", TYPE_SPEED)
    who = speaker or entry.get("speaker")
    hook = getattr(builtins, "hoeba_dialogue", None)
    if hook is not None:
        try:
            if LOG.active:
                LOG.flush()
            hook(who, entry["line"], spd)
            return
        except SystemExit:
            raise
        except Exception:
            pass                      # pop-up failed -> fall back to the normal typed line
    _reveal(entry["line"], spd)


def apply_effects(target, effect):
    """Normalizes skill['effect'] application — handles None, a single dict, a list of
    dicts, and the 'bleed_execute' string trigger. Multi-effect lists print as ONE
    combined status line via apply_status_batch instead of one line per effect."""
    if not effect:
        return
    if effect == "bleed_execute":
        bleed_explode(target)
    elif isinstance(effect, list):
        apply_status_batch(target, effect)
    else:
        apply_status(target, effect)


def show_skills(user):
    for i, s in enumerate(user.skills, 1):    # ← add , 1
        print(f"{i}: {s}")

def ask_assist(user):
    if user.bullet_stack <= 0:
        return False

    choice = input(f"{user.name} Use Assist Shot? (y/n): ").strip().lower()
    return choice == "y"

def get_valid_targets(targets):
    # filter out ranger protected enemies if other enemies exist
    normal = [t for t in targets if not getattr(t, 'is_ranger_protected', False)]
    rangers = [t for t in targets if getattr(t, 'is_ranger_protected', False)]

    # if there are normal enemies, only show them
    if normal:
        return normal
    # if only rangers left, they become targetable
    return rangers



def use_skill(user, targets, allies):
    sync_equipment_skills(user)          # skills from equipped weapons / armor / artifacts always show up
    menu_text(f"\n{user.name} Skills:")


    valid_choices = []
    

    for i, s in enumerate(user.skills, 1):    
        key = normalize(s)

        if key not in skills:
            menu_text(f"{i}: {s} (❌ not found)")
            continue

        skill = skills[key]

        # -------- REQ CHECK --------
        req = skill.get("req")
        if req and normalize(req) not in {normalize(r) for r in user.used_skills_this_battle}:
            menu_text(f"{i}: {s} ⛔ REQ: Use {req} first")
            continue

        # -------- MIN TURN CHECK (skills.json "min_turn": N = usable from this unit's N-th turn) --------
        min_turn = skill.get("min_turn", 0)
        if user.turn_counter < min_turn:
            menu_text(f"{i}: {s} ⛔ LOCKED: usable from turn {min_turn} (now turn {user.turn_counter})")
            continue

        # -------- SP COST --------
        san_gain = skill.get("sanity_gain", 0)
        san_cost = skill.get("sanity", 0)
        if san_gain:
            san_display = f"+{san_gain}"
        else:
            san_display = f"-{san_cost}"

        # -------- AP COST --------
        act_cost = skill.get("ap_cost", 1)
        act_display = f"-{act_cost}"

        # -------- RANGE TYPE --------
        range_type = skill.get("type", "???").upper()

        menu_text(f"{i}: {s} 「SAN: {san_display}」「ACT: {act_display}」「{range_type}」")
        valid_choices.append(i)

    # go back to player turn/action menu
    # FIX: nothing usable -> go back to the action menu (no hang)
    if not valid_choices:
        print("No usable skills!")
        return "fail"

    # FIX: accept the REAL skill numbers (locked or missing skills are skipped, not renumbered)
    choice = safe_input("Pick skill (X to cancel): ", valid_choices, allow_cancel=True)

    if choice is None:
        return "fail"

    if choice not in valid_choices:
        print("Invalid choice")
        return "fail"   # FIX: was a bare return, which ended the turn with no action

    skill_name = normalize(user.skills[choice - 1])

    if skill_name not in skills:
        print("Skill not found:", skill_name)
        return "fail"   # FIX: was a bare return, which ended the turn with no action
    
    if skill_name not in skills:
        print("Skill not found:", skill_name)
        return "fail"   # FIX: was a bare return, which ended the turn with no action

    skill = skills[skill_name]

    # -------- AP COST CHECK --------
    ap_cost = skill.get("ap_cost", 1)   # ← default attack cost is now 1

    if user.ap < ap_cost:
        print(f"Not enough AP! Need {ap_cost}, have {user.ap}")
        return "fail"

    cost = skill.get("sanity", 0)

    # FIX: check SP BEFORE spending anything, so a failed check costs nothing
    if user.sanity < cost:
        print("Not enough sanity!")
        return "fail"

    # remember AP / SP so a cancelled skill can give them back (see heal_ally below)
    resources_before = (user.ap, user.sanity, set(user.used_skills_this_battle))

    user.ap -= ap_cost
    user.used_skills_this_battle.add(skill_name)

    user.use_sanity(cost)

    announce_skill(user, user.skills[choice - 1])   # Player uses "SKILL"  (typed on first log line)

    if "sanity_gain" in skill:
        user.add_sanity(skill["sanity_gain"])
        type_text(f"{user.name} Recovered Sanity")



    if skill.get("type") == "bullet_charge":
        user.add_bullet_stack(targets)
        return
    
    
    if user.bullet_stack >= user.max_bullet_stack and user.bullet_mode != "overcharge":
        bullet_explosion(user, targets)
        return
    
    if user.bullet_mode == "overcharge":
        type_text(f"{user.name} is OVERCHARGED - OVERCHARGE BURST is ready after this skill!")

    

    # -------- SINGLE --------

    elif skill.get("type") == "single":
        valid_targets = get_valid_targets(targets)

        # FIX: locked targets get no number; pickable targets are numbered 1..N like valid_targets
        for t in targets:
            if t not in valid_targets:
                print(f"  [LOCKED] {t.name} (Cannot be targeted while other enemies are alive)")
        for i, t in enumerate(valid_targets, 1):
            print(f"  {i}: {t.name} (HP: {t.hp}/{t.max_hp} | STG: {t.stg}/{t.max_stg})")

        idx = safe_input("Pick target: ", range(1, len(valid_targets) + 1))
        if idx < 0 or idx > len(valid_targets):
            print("Invalid target")
            return

        target = valid_targets[idx - 1]

        # 1. calculate FIRST
        dmg = calculate_damage(user, skill)

        # -------- THE BEST DEFENSE: spend every remaining stack as flat bonus damage (Charged Obliterate) --------
        if skill.get("spend_best_defense"):
            spent = int(user.damage_stack)
            if spent > 0:
                dmg += spent
                user.damage_stack = 0
                type_text(f"{user.name} The Best Defense: {spent} stack(s) spent (+{spent} damage)")

        # FIX: ask about Bullet Stack BEFORE the hit, so the bonus really adds damage
        if user.bullet_stack > 0:
            use_stack = input("Use Bullet Stack? (y/n): ").strip().lower()

            if use_stack == "y":
                max_use = min(3, user.bullet_stack)
                stacks_to_use = safe_input(f"How many stacks? (1-{max_use}): ", range(1, max_use + 1))

                bonus = stacks_to_use * 5
                dmg += bonus
                user.bullet_stack -= stacks_to_use
                type_text(f"{user.name} uses {stacks_to_use} stacks (+{bonus})")

        dmg_info = target.take_damage(dmg, attacker=user)
        dmg_text(target.name, dmg_info, target)
        trigger_passive("on_player_hit", user)
        trigger_passive("on_attack_hit", user, target)   # ← ADD

        # -------- SHEATHED BLADE: BLEED ON HIT --------
        if getattr(user, "sheathed_blade_active", False):
            apply_status(target, {"type": "bleed", "value": 2, "duration": 1, "kind": "dot", "stack": 2})
            bleed_stacks = len(target.status.get("bleed", []))
            type_text(f"{user.name} Sheathed Blade: Inflicts Bleed! 「2 Potency」「1 Count」「Total: {bleed_stacks} Stack(s)」")

        
        # 2. resolve counter
        target.resolve_counter()
        if is_img_skill(skill):
            for ally in allies:
                if ally != user:
                    trigger_bullet_assist(ally, targets)

        # (the Bullet Stack question moved up, before the hit)

        # 4. apply effects (debuff) separately
        if "effects" in skill:
            for eff in skill["effects"]:
                apply_effect(target, eff)

        if not target.is_alive():
            trigger_passive("on_kill", user, target)

        # FIX: removed the extra Assist Shot prompt that was here. It asked twice and its
        #      "return" skipped the skill's effect. Assist Shot is now asked ONCE, at the start
        #      of this unit's next turn (assist_pending), like it already worked before.

        # -------- BLEED_EXECUTE / TARGET EFFECT --------
        apply_effects(target, skill.get("effect"))

        # -------- SKILL STUN (skills.json "stun_chance") --------
        try_skill_stun(user, target, skill)

        # -------- SELF EFFECT --------
        if "self_effect" in skill:
            apply_status(user, skill["self_effect"])

        return
    
    # -------- AOE --------
    elif skill.get("type") == "aoe":
        print("AOE attack!")    

        e = skill.get("effect")

        for t in targets:
            if "scale" in skill:                               # ← only deal damage if scale exists
                dmg = calculate_damage(user, skill)
                dmg_info = t.take_damage(dmg, attacker=user)
                dmg_text(t.name, dmg_info, t)
                trigger_passive("on_attack", user, t)

            if e:
                apply_effects(t, e)   # FIX: handles dict, list and "bleed_execute"
        
        if is_img_skill(skill):
            for ally in allies:
                if ally != user:
                    trigger_bullet_assist(ally, targets)
        
        # -------- SELF BUFF --------
        if "self_buff" in skill:
            sb = skill["self_buff"]
            if sb["type"] == "stat_boost":
                # FIX: temp_stats must hold {"value", "duration"} dicts, same as every other buff
                for stat in sb["stat"]:
                    apply_temp_stat_buff(user, {
                        "stat": stat,
                        "value": sb["value"],
                        "duration": sb["duration"]
                    }, show_log=False)
                # -------- DYNAMIC BUFF TEXT --------
                stat_text = ", ".join(f"{s.upper()}+{sb['value']}" for s in sb["stat"])
                type_text(f"{user.name} {stat_text} for {sb['duration']} turn(s)!")

        return
    
    elif skill.get("type") == "aoe_3":
        count = min(3, len(targets))
        chosen = random.sample(targets, count)

        type_text(f"Its Hit {count} targets")

        # 1. damage first
        for t in chosen:
            dmg = calculate_damage(user, skill)
            dmg_info = t.take_damage(dmg, attacker=user)

            dmg_text(t.name, dmg_info, t)

            if not t.is_alive():
                trigger_passive("on_kill", user, t)

        # 2. apply target effects
        for t in chosen:
            apply_effects(t, skill.get("effect"))

        # 3. apply self effect
        if "self_effect" in skill:
            apply_status(user, skill["self_effect"])

        if is_img_skill(skill):
            for ally in allies:
                if ally != user:
                    trigger_bullet_assist(ally, targets)
        return
                    

    # -------- ALL --------
    elif skill.get("type") == "aoe_all":
        type_text("Attack everyone!")
        everyone = targets + allies

        for t in everyone:
            if t == user:
                continue
                
            dmg = calculate_damage(user, skill)
            dmg_info = t.take_damage(dmg, attacker=user)

            if "effect" in skill:
                apply_effects(t, skill["effect"])

            dmg_text(t.name, dmg_info, t)

        return
    # -------- HEAL --------
    elif skill.get("type") == "heal":
        for i, a in enumerate(allies, 1):         # ← add , 1
            print(f"{i}: {a.name} (HP: {a.hp})")

        idx = safe_input("Pick ally: ", range(1, len(allies) + 1))   # FIX: include the last ally
        if idx < 1 or idx > len(allies):
            print("Invalid target")
            return

        ally = allies[idx - 1]   # FIX: menu starts at 1
        heal = skill.get("heal", 0)
        ally.heal(heal)
        type_text(f"{ally.name} healed {heal}")

    # -------- BUFF --------
    elif skill.get("type") == "buff":
        e = skill.get("effect", {})

        if skill.get("best_defense_shield"):          # Indestructible
            if not apply_best_defense_shield(user):
                # nothing stored: nothing to shield with -> give AP / SP back, the turn goes on
                print(f"{user.name} has no The Best Defense stacks to spend!")
                LOG.announce = None   # drop the queued 'uses "..."' line, the skill did not happen
                user.ap, user.sanity, user.used_skills_this_battle = resources_before
                return "fail"

        elif e.get("type") == "guard":
            user.is_guarding = True
            type_text(f"{user.name} is guarding!")

        elif e.get("type") == "stg_boost":
            add_stg_boost(user, e["value"], e["duration"])

        return    


     # -------- TRANSFORM --------
    elif skill.get("type") == "transform":

        if skill.get("target") == "aoe":
            transform_text("Transform")

            for t in targets:
                dmg = calculate_damage(user, skill)
                dmg_info = t.take_damage(dmg)
                dmg_text(t.name, dmg_info, t)

    # -------- REVERT TRANSFORM --------
        user.transform(skill["new_skills"])
        return
    
    elif skill.get("type") == "revert_attack":

        # 1) revert form
        if user.is_transformed:
            user.revert_transform()

        # 2) เลือกเป้าหมาย
        valid_targets = get_valid_targets(targets)   # ← filter first

        for i, t in enumerate(valid_targets, 1):  # ← add , 1
            tag = " [Protected]" if getattr(t, 'is_ranger_protected', False) else ""
            print(f"{i}: {t.name}{tag} (HP: {t.hp}/{t.max_hp} | STG: {t.stg}/{t.max_stg})")

        idx = safe_input("Pick target: ", range(1, len(valid_targets) + 1))
        if idx < 0 or idx > len(valid_targets):
            print("Invalid target")
            return

        target = valid_targets[idx - 1]

        

        # 3) ทำดาเมจ single
        dmg = skill.get("damage", 0)

        target.take_damage(dmg, attacker=user)

        type_text(f"{user.name} reverts and strikes {target.name} for {dmg}")

        return
        
    elif skill.get("type") == "remove_from_battle":

        # FIX: only PARTY members can be removed (the list used to include the enemies too)
        all_possible = [a for a in allies if a.is_alive()]

        for i, t in enumerate(all_possible, 1):
            menu_text(f"{i}: {t.name} (HP: {t.hp}/{t.max_hp})")

        idx = safe_input("Pick party member: ", range(1, len(all_possible) + 1))

        target = all_possible[idx - 1]

        remove_from_battle(target, remover=user)

        return
    
    elif skill.get("type") == "buff_and_revert":

        # 1) เลือก ally เท่านั้น
        for i, a in enumerate(allies, 1):         # ← add , 1
            print(f"{i}: {a.name} (HP: {a.hp})")

        idx = safe_input("Pick ally: ", range(1, len(allies) + 1))   # FIX: numbers shown are 1..N

        if idx < 1 or idx > len(allies):
            print("Invalid target")
            return

        target = allies[idx - 1]                  # ← subtract 1

        # 2) บัฟดาเมจ
        add_damage_buff(target, skill["value"], skill.get("duration", 1))

        # 3) revert ผู้ใช้
        if user.is_transformed:
            user.revert_transform()

        type_text(f"{user.name} Buffs {target.name} Then Returns to Normal")

        return
    
    elif skill.get("type") == "damage_shield":     # legacy type, same behaviour as Indestructible
        if not apply_best_defense_shield(user):
            print(f"{user.name} has no The Best Defense stacks to spend!")
            LOG.announce = None   # drop the queued 'uses "..."' line, the skill did not happen
            user.ap, user.sanity, user.used_skills_this_battle = resources_before
            return "fail"


    #========== TEAM SUPPORT =========
    elif skill.get("type") == "team_support":

        type_text(f"{user.name} used Fushimi Inari!")

        team = []
        for t in allies + [user]:
            if t not in team:
                team.append(t)

        summary = []
        for t in team:
            # 🔹 ฟื้น sanity
            t.add_sanity(skill["heal_sanity"])

            # 🔹 ให้ Immortal Shield
            t.immortal_shield = True
            t.immortal_hits = skill["shield_hits"]
            t.immortal_duration = skill["duration"]
            t.immortal_owner = user

            summary.append(f"{t.name} +{skill['heal_sanity']} SP ({t.sanity}/{t.max_sanity}), Shield {skill['shield_hits']}hits/{skill['duration'] - 1}turns")

        type_text(" | ".join(summary))


    elif skill.get("type") == "team_buff":

        type_text(f"{user.name} used The Realm of Gods!")

        team = []
        for t in allies + [user]:
            if t not in team:
                team.append(t)

        for t in team:

            # 🔹 apply buff แบบไม่ print
            apply_temp_stat_buff(t, {
                "stat": "str",
                "value": skill["value"],
                "duration": skill["duration"]
            }, show_log=False)

            apply_temp_stat_buff(t, {
                "stat": "img",
                "value": skill["value"],
                "duration": skill["duration"]
            }, show_log=False)

            # 🔥 print ทีเดียว
            type_text(f"{t.name} gains +{skill['value']} STR +{skill['value']} IMG for {skill['duration'] - 1} turn(s)")

    #========== SELF SUPPORT =========
    elif "self_buff" in skill:
        b = skill["self_buff"]

        if b["type"] == "damage_reduction":
            add_damage_reduction(user, b["value"], b["duration"])
            type_text(f"{user.name} gains damage reduction ({b['value']}x) for {b['duration']} turn(s)")
    
    if user.bullet_mode == "overcharge":
        use = input("Use OVERCHARGE BURST? (y/n): ").lower()
        if use == "y":
            for enemy in targets:
                dmg = int(user.stats["img"] * 2)
                enemy.take_damage(dmg, attacker=user)

            type_text(f"{user.name} OVERCHARGE BURST!")

            user.bullet_stack = 0
            user.bullet_mode = "normal"

    # -------- HEAL ALLY --------
    if skill.get("type") == "heal_ally":   # FIX: was elif, so heal_ally was skipped while overcharged
        # show allies to pick from
        if not allies:
            type_text("No allies to heal!")
            return

        print(f"\n  [Allies]")
        for i, a in enumerate(allies, 1):
            print(f"  {i}. {a.name} (HP: {a.hp}/{a.max_hp} | STG: {a.stg}/{a.max_stg})")

        choice = input("\nPick ally to heal (0 to cancel): ").strip()
        if not choice.isdigit() or int(choice) == 0 or int(choice) > len(allies):
            # FIX: cancelled -> give back AP / SP and return to the action menu
            user.ap, user.sanity, user.used_skills_this_battle = resources_before
            user.assist_pending = False
            return "fail"

        target = allies[int(choice) - 1]

        heal_hp  = skill.get("healHP", 0)
        heal_stg = skill.get("healSTG", 0)

        target.hp  = min(target.hp  + heal_hp,  target.max_hp)
        target.stg = min(target.stg + heal_stg, target.max_stg)

        type_text(f"{user.name} heals {target.name}! (+{heal_hp} HP, +{heal_stg} STG) | HP: {target.hp}/{target.max_hp} | STG: {target.stg}/{target.max_stg}")
        return
             
# ----------- HELPERS -----------

def get_targets(team):
    return [c for c in team if c.is_alive() and c.in_battle]

def choose_target_by_aggro(targets):
    normal  = [t for t in targets if not getattr(t, 'is_ranger_protected', False)]
    pool    = normal if normal else targets   # ← if no normal targets, use all

    total   = sum(t.aggro for t in pool)
    r       = random.uniform(0, total)
    current = 0

    for t in pool:
        current += t.aggro
        if r <= current:
            return t

    return pool[-1]
        
def update_stun_and_stagger(character):
    """Runs the stun cycle for one unit. Returns True when the unit must skip its turn.
    stun_state 1 = stunned (skips) -> 2 = recovering (skips) -> 3 = stagger restored (acts again)."""
    if character.stun_state == 1:
        type_text(f"{character.name} is Stunned and Skips Turn")
        character.stun_state = 2
        return True

    elif character.stun_state == 2:
        type_text(f"{character.name} Stagger Recovered")
        character.stun_state = 3
        return True

    elif character.stun_state == 3:
        character.stg = character.max_stg
        character.stg_broken = False
        character.stun_state = 0
        type_text(f"{character.name}'s Stagger is Fully Restored!")
        # no skip here: the unit can act normally now

    # -------- PLAIN SKILL STUN (Strike): skip this turn only, the stagger bar is not touched --------
    if getattr(character, "stun_turns", 0) > 0:
        character.stun_turns -= 1
        type_text(f"{character.name} is Stunned and Skips Turn")
        return True

    return False

def apply_my_own_judgement(character, target, amount):
    if amount <= 0:
        return
    current = character.my_own_judgement.get(target.name, 0)
    character.my_own_judgement[target.name] = current + amount
    total = character.my_own_judgement[target.name]
    type_text(f"{target.name} My Own Judgement: {total}/10")
    check_personal_judgement(character, target)

def apply_hit(character, t, skill):
    """Shared hit resolution for single/aoe/aoe_3: damage, on-hit passive, judgement stacks.
    Caller still handles skill['effect'] application (varies slightly per branch)."""
    dmg = calculate_damage(character, skill)
    dmg_info = t.take_damage(dmg, attacker=character)
    if dmg_info.get("dodged") or dmg_info.get("missed"):
        return dmg_info
    trigger_passive("on_attack_hit", character, t)
    dmg_text(t.name, dmg_info, t)

    check_personal_judgement(character, t)

    moj = skill.get("my_own_judgement", 0)
    if moj > 0:
        apply_my_own_judgement(character, t, moj)

    return dmg_info


# ----------- CAMPAIGN ---------

campaigns = {
    "C-A": {
        "name": "Goblin Ambush",
        "description": "A small group of goblins blocks your path.",
        "enemies": [("Spear Goblin", "enemy"), ("Archer Goblin", "enemy")],
        "reward": {"Health Potion": 1}
    },
    "C-B": {
        "name": "The Orc",
        "description": "A massive orc stands in your way.",
        "enemies": [("Orc", "enemy")],
    },
    "C-S": {
        "name": "The Cold-Blood Murderer",
        "description": "A mercenary turned murderer, and the beast tamer who walks beside him.",
        "enemies": [("Schwinn, The Cold-Blood Murderer", "enemy"), ("???, The Beast Tamer", "enemy")],
    },
}

def preview_battle(campaign):
    print(f"\n=== {campaign['name']} ===")
    print(f"\nPlayers")
    for i, p in enumerate(players, 1):
        print(f"{i}. {p.name} (HP:{p.hp} STG:{p.stg} SPD:{p.get_speed()})")

    print(f"\nEnemies")
    for i, (name, _) in enumerate(campaign["enemies"], 1):
        p = enemy_presets.get(name)
        if p is None:   # FIX: unknown enemy name no longer crashes the preview
            print(f"{i}. {name} (NOT FOUND in enemies.json!)")
            continue
        print(f"{i}. {name} (HP:{p['hp']} STG:{p.get('stg', 0)} SPD:{p['speed']})")

    confirm = input("\nEngage? (y/n): ").strip().lower()
    return confirm == "y"


def choose_campaign():
    code = input("\nType campaign code to engage the battle (or BACK to cancel): ").strip().upper()

    if code == "BACK":
        return None   # ← cancel signal

    if code == "CUSTOM":
        campaign = custom_battle()
        if campaign is None:
            return choose_campaign()
    elif code not in campaigns:
        print("Invalid code!")
        return choose_campaign()
    else:
        campaign = campaigns[code]

    if not preview_battle(campaign):
        return choose_campaign()  # loop back if declined

    return campaign


def custom_battle():
    print("\n=== CUSTOM BATTLE ===")
    print("(type BACK at any time to cancel)")
    names = list(enemy_presets.keys())

    for i, name in enumerate(names):
        p = enemy_presets[name]
        print(f"{i}: {name} (HP:{p['hp']} SPD:{p['speed']})")

    enemies = []
    while True:
        idx = input("Pick enemy (or DONE to finish, BACK to cancel): ").strip().upper()

        if idx == "BACK":
            return None   # ← cancel signal

        if idx == "DONE":
            if not enemies:
                print("Pick at least one enemy!")
                continue
            break

        if not idx.isdigit() or int(idx) >= len(names):
            print("Invalid choice")
            continue

        name = names[int(idx)]
        enemies.append((name, "enemy"))
        print(f"Added {name}. Current lineup: {[e[0] for e in enemies]}")

    return {"name": "Custom Battle", "enemies": enemies}

def spawn_enemy(name):
    if name not in enemy_presets:   # FIX: skip unknown enemies instead of crashing
        print(f"Enemy '{name}' not found in enemies.json - skipped")
        return None
    p = enemy_presets[name]
    stats = p.copy()
    stats.pop("hp")
    stats.pop("speed")
    stats.pop("skills")
    stats.pop("phase2", None)   # second-phase data stays in enemy_presets

    char = Character(
        name,
        p["hp"],
        p["speed"],
        p["skills"],
        "enemy",
        stats
    )
    char.ai_profile = p.get("ai", "aggressive")  # ← ADD THIS
    char.passives = [dict(x) if isinstance(x, dict) else x for x in p.get("passives", [])]   # FIX: own copy
    char.sanity     = p.get("sanity", 50)    # ← ADD
    char.max_sanity = p.get("sanity", 50)
    char.final_hunt_used = False
    char.skill_history = []   # ← should be here
    char.used_skills_this_battle = set()
    char.corpse_consuming_ready  = False
    char.twisted_sacrifice_used  = False
    char.pending_self_vulnerable = False
    char.masacre_final_used = False

    char.stagger_count          = 0
    char.overturn_actions       = 0
    char.their_sacrifice_active = False
    char.roots_used             = False
    char.apertura_used          = False
    char.ellas_sangre_used      = False
    char.massacre_climax_used   = False
    char.tu_sentencia_count     = 0
    char.cortes_count           = 0
    char.players_killed         = 0
    char.my_own_judgement       = {}
    char.phase_transformed      = False

    # -------- RANGER PASSIVE --------
    for passive in char.passives:
        if ptype(passive) == "Ranger":   # FIX: also works for passives written as plain text
            char.is_ranger_protected = True
            break

    # -------- BATTLE-LONG PASSIVES (applied once, when the enemy is created = start of the battle) --------
    pnames = {str(ptype(p)).replace(" ", "_") for p in char.passives}

    if "Night_Hunt" in pnames:                 # STR +2, IMG +2
        char.stats["str"] = char.stats.get("str", 0) + 2
        char.stats["img"] = char.stats.get("img", 0) + 2

    if "Night_Hunt_:_Alpha" in pnames:         # STG +5, STR / IMG / SPD +2
        char.stg += 5
        char.max_stg += 5
        char.stats["str"] = char.stats.get("str", 0) + 2
        char.stats["img"] = char.stats.get("img", 0) + 2
        char.speed += 2
        char.base_speed += 2

    if "Yearning_Thirst" in pnames:            # STG +10, Max SAN +10
        char.stg += 10
        char.max_stg += 10
        char.max_sanity += 10
        char.sanity += 10                      # the extra SAN starts filled, like the rest

    if "Darkness-Seal_:_Bloodthirst_Desire" in pnames:   # Schwinn: STR +2, IMG +1 for the whole battle
        char.stats["str"] = char.stats.get("str", 0) + 2
        char.stats["img"] = char.stats.get("img", 0) + 1
    if name == TAMER:
        char.summons = []
        char.ritual_uses = 0
        char.hunt_unlocked = False
        char.hunt_off = 0
        char.overturn_off = 0
        char.war_cry_ready_turn = -1
        char.counters_left = 2
        char.bleed_applied = 0
        char._acts = 0
        char._sang_pending = False
        char._skip_dec = False
    if name == SCHWINN:
        char.schwinn_phase = 1
        char.bleed_applied = 0
        char.helping_hand_used = False

    apply_fractured_core(char)                 # only does something for the Reflection form
    # "The Alpha", "Pseudo_Chaos_Corruption", "His_Portrait_and_Reflection" are cosmetic (lore only)

    return char

def update_ranger_protection(enemies, killed_count):
    for e in enemies:
        if e.is_ranger_protected and killed_count > 0:
            e.is_ranger_protected = False
            type_text(f"{e.name} can now be prioritized!")

# ----------- ENEMY AI -----------

def ai_pick_skill(character, targets):
    available = []

    for skill_name in character.skills:
        key = normalize(skill_name)
        if key not in skills:
            continue
        skill = skills[key]

        # -------- REQ CHECK --------
        req = skill.get("req")
        if req and normalize(req) not in {normalize(r) for r in character.used_skills_this_battle}:
            continue

        # -------- REQ USES (skills.json "req_uses": {"Skill": times}) --------
        ru = skill.get("req_uses")
        if ru and any(character.skill_history.count(n) < k for n, k in ru.items()):
            continue

        # -------- ONCE PER BATTLE CHECK --------
        if skill.get("min_turn", 0) > character.turn_counter:   # skills.json "min_turn"
            continue
        if skill.get("once_per_battle") and skill_name in character.used_skills_this_battle:   # FIX: per skill
            continue

        # -------- HP THRESHOLD CHECK --------
        hp_threshold = skill.get("hp_threshold")
        if hp_threshold and character.hp / character.max_hp > hp_threshold:
            continue

        # -------- SANITY CHECK --------
        cost = skill.get("sanity", 0)
        has_prelude = any(
            ptype(p) in ("Prelude_To_Corrosion", "The_Chaosborn")
            for p in (character.passives if isinstance(character.passives, list) else [character.passives])
        )
        if cost != 999 and not has_prelude and character.sanity < cost:
            continue

        weight = skill.get("ai_weight", 1)
        available.append((skill_name, skill, weight))

    # -------- ADD FOCUS AND GUARD AS OPTIONS --------
    has_prelude = any(
        ptype(p) in ("Prelude_To_Corrosion", "The_Chaosborn")
        for p in (character.passives if isinstance(character.passives, list) else [character.passives])
    )
    if not has_prelude:
        available.append(("Focus", {"type": "Focus"}, 1))   # ← skip for Corrupted Corpse

    available.append(("Guard", {"type": "Guard"}, 1))

    return available


def ai_pick_target(character, targets, allies, profile):

    if not targets:
        return None

    # -------- CHAOS CORE (all forms): indiscriminate, anyone can be hit --------
    if str(character.name).startswith("Chaos Core"):
        pool = [t for t in targets if not getattr(t, "is_ranger_protected", False)] or targets
        return random.choice(pool)

    hp_ratio = character.hp / character.max_hp

    # -------- AGGRESSIVE --------
    if profile == "aggressive":
        # always hunt lowest HP
        return min(targets, key=lambda t: t.hp)

    # -------- BERSERKER --------
    elif profile == "berserker":
        if hp_ratio < 0.3:
            # enraged — target highest HP to maximize chaos
            return max(targets, key=lambda t: t.hp)
        else:
            # normal — random
            return random.choice(targets)

    # -------- TACTICAL --------
    elif profile == "tactical":
        # target anyone with a damage buff first
        buffed = [t for t in targets if total_damage_mult(t) > 1.0 or t.stat_mult.get("str", 1.0) > 1.0]
        if buffed:
            return min(buffed, key=lambda t: t.hp)
        # otherwise target lowest HP
        return min(targets, key=lambda t: t.hp)

    # -------- SUPPORT --------
    elif profile == "support":
        # support profiles attack random — they prioritize allies via skill logic
        return random.choice(targets)

    # fallback
    return choose_target_by_aggro(targets)


def ai_pick_weighted_skill(available, character, targets, profile):
    hp_ratio = character.hp / character.max_hp
    adjusted = []

    blood_howl_used = "Blood Howl" in character.used_skills_this_battle
    last_3 = character.skill_history[-3:]
    blood_howl_thrice = last_3.count("Blood Howl") >= 3

    # -------- CHAOS CORE STATUE FORM --------
    is_statue = "Ruptured Pierce" in character.skills

    # -------- CHAOS CORE REFLECTION FORM --------
    is_reflection = "Apertura de la Masacre : Realizar" in character.skills

    for skill_name, skill, weight in available:
        w = weight

        # -------- FOCUS/GUARD (checked first — must apply regardless of form/character type) --------
        if skill_name == "Focus":
            w = 3 if character.sanity < 20 else 0.01
        elif skill_name == "Guard":
            w = 2 if hp_ratio < 0.4 else 0.01

        # -------- STATUE FORM WEIGHTS --------
        elif is_statue:
            if skill_name == "Ruptured Pierce":
                w = 4
            elif skill_name == "Tremorous Calling":
                w = 2
            # Roots and Twisted Consequence are auto-handled, skip
            elif skill_name in ("Roots of its own", "Twisted Consequence"):
                continue

        # -------- REFLECTION FORM WEIGHTS --------
        elif is_reflection:
            if skill_name == "Empuje de raices":
                w = 5
            elif skill_name == "Lodo Escalonado Rapido":
                w = 3
            # all auto-skills skip here
            elif skill_name in (
                "Apertura de la Masacre : Realizar",
                "Cortes Extendidos",
                "Ellas Sangre, Yo la Consumo",
                "Tu Sentencia",
                "Massacre Climax: Juego de rapiere diabolico",
                "Masacre Final: El movimiento de conclusion"
            ):
                continue

        # -------- BLOOD HOWL (Scarlet Wolf) --------
        elif skill_name == "Blood Howl":
            if not blood_howl_used:
                w = 10
            elif blood_howl_thrice:
                continue
            elif character.sanity < 20:
                w = 5
            else:
                w = 0.01

        elif skill_name == "Bite for Blood":
            w = 6 if blood_howl_used else 0.01
        elif skill_name == "Mark for Desire [Blood]":
            w = 2 if blood_howl_used else 0.01

        # -------- FINAL HUNT --------
        elif skill_name == "Final Hunt : Bloodthirst Rush down":
            if hp_ratio < 0.3 and blood_howl_used and not character.final_hunt_used:
                w = 1000
            else:
                continue

        # -------- SKIP ZERO WEIGHT --------
        if w <= 0:
            continue

        # -------- PROFILE ADJUSTMENTS --------
        if profile == "berserker" and hp_ratio < 0.3:
            w *= 3
        elif profile == "tactical":
            if any("vulnerable" in t.status or "fragile" in t.status for t in targets):
                w *= 2
        elif profile == "aggressive":
            if skill.get("type") in ("aoe", "aoe_3") and len(targets) > 1:
                w *= 2

        adjusted.append((skill_name, skill, w))

    # -------- FALLBACK --------
    if not adjusted:
        return available[0][0], available[0][1]

    # -------- WEIGHTED RANDOM PICK --------
    total = sum(w for _, _, w in adjusted)
    r = random.uniform(0, total)
    current = 0
    for skill_name, skill, w in adjusted:
        current += w
        if r <= current:
            return skill_name, skill

    return adjusted[-1][0], adjusted[-1][1]




# def ai_flavor_text(character, situation):
#     profile = character.ai_profile
#     name = character.name

#     texts = {
#         "berserker": {
#             "low_hp":    f"{name} is ENRAGED! Their eyes go bloodshot!",
#             "kill":      f"{name} lets out a savage roar!",
#             "default":   f"{name} charges forward recklessly!"
#         },
#         "aggressive": {
#             "low_hp":    f"{name} zeroes in on the weakest target!",
#             "kill":      f"{name} smells blood!",
#             "default":   f"{name} presses the attack!"
#         },
#         "tactical": {
#             "low_hp":    f"{name} recalculates... and strikes precisely.",
#             "kill":      f"{name} identifies the opening.",
#             "default":   f"{name} waits for the right moment..."
#         },
#         "support": {
#             "low_hp":    f"{name} rallies their allies!",
#             "kill":      f"{name} calls for a coordinated strike!",
#             "default":   f"{name} supports from behind."
#         },
#     }

#     profile_texts = texts.get(profile, texts["aggressive"])
#     text = profile_texts.get(situation, profile_texts["default"])
#     type_text(text)

def check_personal_judgement(character, target):
    if not any(ptype(p) == "Personal_Judgement" for p in (character.passives if isinstance(character.passives, list) else [])):
        return

    count = character.my_own_judgement.get(target.name, 0)
    if count >= 10:
        type_text(f"⚖ PERSONAL JUDGEMENT! {target.name} has 10 My Own Judgement stacks!")
        # auto-use Tu Sentencia
        tu_skill = skills.get(normalize("Tu Sentencia"))
        if tu_skill:
            dmg = int((character.stats.get("str", 0) + character.stats.get("img", 0)) * 1.0)
            dmg_info = target.take_damage(dmg, attacker=character)
            dmg_text(target.name, dmg_info, target)
            trigger_passive("on_attack_hit", character, target)
            character.tu_sentencia_count += 1
            type_text(f"Tu Sentencia activated!")

        # reset stack
        character.my_own_judgement[target.name] = 0
        type_text(f"{target.name} My Own Judgement reset to 0!")

# ----------- SCHWINN, THE COLD-BLOOD MURDERER (secret boss) -----------
SCHWINN   = "Schwinn, The Cold-Blood Murderer"
TAMER     = "???, The Beast Tamer"
BLIND_MAX = 6
BLEED_SRC = None   # unit whose applied bleed potency is being counted this turn (The Bleeder heal)

SCHWINN_LINES = {
    ("This Great Meal…Is Resisting?", "before"): "How stubborn…",
    ("More Blood… I need it more!",   "after"):  "This is not enough…",
    ("Let Me Kill You!",              "before"): "Blood, I need to drink your blood…",
    ("Why Won't You DIE!?",           "after"):  "Heheheha…HAHAHAHAH!!",
}

def has_passive(c, name):
    return any(str(ptype(p)).replace(" ", "_") == name
               for p in (c.passives if isinstance(c.passives, list) else []))

def is_schwinn(c):
    return getattr(c, "name", None) == SCHWINN

def blind_count(t):
    return len(t.status.get("blind", []))

def remove_blind(t, n):
    n = min(n, blind_count(t))
    if n <= 0:
        return 0
    del t.status["blind"][:n]
    if not t.status["blind"]:
        del t.status["blind"]
    type_text(f"{t.name} loses {n} Blind ({blind_count(t)} left)")
    return n

def schwinn_say(c, skill_name, when):
    line = SCHWINN_LINES.get((skill_name, when))
    if line:
        type_text(f"{c.name}: “{line}”")

def schwinn_adjust(c, skill_name, skill, target):
    """Shadow Slash: IMG x0.5 normally, IMG x0.75 if the target already has Blind."""
    if is_schwinn(c) and skill_name == "Shadow Slash" and blind_count(target) > 0:
        skill = dict(skill)
        skill["scale"] = {"str": 1.0, "img": 0.75}
    return skill

def schwinn_post(c, skill_name, targets):
    """After a normal skill resolves: after-dialogue, and Why Won't You DIE!? strips 1 Blind from every enemy."""
    if not is_schwinn(c):
        return
    if skill_name == "Why Won't You DIE!?":
        for t in targets:
            if t.is_alive():
                remove_blind(t, 1)
    schwinn_say(c, skill_name, "after")

def schwinn_sp_turn(c):
    ph2 = getattr(c, "schwinn_phase", 1) == 2
    amt = 12 if ph2 else 8
    nm = "Bloodthirst Desire II" if ph2 else "Darkness-Seal : Bloodthirst Desire"
    c.sanity -= amt
    type_text(f"{c.name} {nm}: -{amt} SP ({c.sanity}/{c.max_sanity})")
    check_panic(c)

def schwinn_flush_hit_sp(c):
    if getattr(c, "_sp_hit_pending", False):
        c._sp_hit_pending = False
        ph2 = getattr(c, "schwinn_phase", 1) == 2
        gain = 18 if ph2 else 12
        nm = "Bloodthirst Desire II" if ph2 else "Darkness-Seal : Bloodthirst Desire"
        c.add_sanity(gain)
        type_text(f"{c.name} {nm}: +{gain} SP ({c.sanity}/{c.max_sanity})")
        check_panic(c)

def schwinn_bleeder_heal(c):
    n = getattr(c, "bleed_applied", 0)
    c.bleed_applied = 0
    if n > 0 and c.is_alive():
        c.heal(n)
        type_text(f"{c.name} The Bleeder: +{n} HP ({c.hp}/{c.max_hp})")

def schwinn_check_phase(c):
    """Yearning Thirst [Schwinn]: HP <= 50% -> BERSERK STAGE (attack pattern #2). No counter resets."""
    if getattr(c, "schwinn_phase", 1) != 1 or not c.is_alive() or c.hp > c.max_hp * 0.5:
        return
    p2 = enemy_presets[SCHWINN]["phase2"]
    c.schwinn_phase = 2
    transform_text(f"\n{'=' * 40}")
    transform_text("BERSERK STAGE  (ATK PATTERN #2)")
    transform_text(f"{'=' * 40}")
    c.skills = list(p2["skills"])
    c.passives = [dict(x) for x in p2["passives"]]
    c.ai_profile = p2.get("ai", "berserker")
    c.stats["str"] = c.stats.get("str", 0) + 1   # Bloodthirst Desire II: STR +3 / IMG +2 in total (was +2 / +1)
    c.stats["img"] = c.stats.get("img", 0) + 1
    type_text(f"{c.name} enters the Berserk Stage! Bloodthirst Desire II: STR +3, IMG +2 in total.")

def _schwinn_hit(c, name, t):
    sk = skills[normalize(name)]
    c.used_skills_this_battle.add(name)
    c.skill_history.append(name)
    apply_hit(c, t, sk)
    if t.is_alive():
        apply_effects(t, sk.get("effect"))
    c.add_sanity(sk.get("sanity_gain", 0))

def schwinn_auto_skills(c, targets, allies):
    """ACT 0 skills that fire by themselves as soon as their condition is met (once per target per check,
    but several targets / several times over the battle are possible)."""
    if not is_schwinn(c) or not c.is_alive():
        return

    # -------- HELPING HAND (phase 2, once per battle) --------
    hh = "Helping Hand [The Beast Tamer] : Blutkreuz-Hinrichtung"
    if (hh in c.skills and not getattr(c, "helping_hand_used", False)
            and c.hp / c.max_hp < 0.30
            and "Let Me Kill You!" in c.used_skills_this_battle
            and any(a.name == TAMER and a.is_alive() for a in allies)):
        valid = get_valid_targets(targets)
        t = ai_pick_target(c, valid, [], c.ai_profile) if valid else None
        if t:
            c.helping_hand_used = True
            type_text(f"{c.name} uses {hh}!")
            type_text(f"[{TAMER}]: “Oi…you look like a fucking mess right now, I should assist ya at least…”")
            type_text(f"[{TAMER}]: “You trash, eat this motherfucker!”")
            _schwinn_hit(c, hh, t)
            apply_status(c, {"type": "desire_acceleration", "value": 2, "duration": 2, "kind": "special", "stack": 2})
            type_text(f"[{TAMER}]: “Look how fucked up you are…pfft…stupid murderer.”")

    # -------- LET ME KILL YOU! (phase 2): target with 2+ Blind, removes 3 Blind --------
    lmk = "Let Me Kill You!"
    if lmk in c.skills:
        for t in list(targets):
            if c.is_alive() and t.is_alive() and blind_count(t) >= 2:
                type_text(f"{c.name} uses {lmk}!")
                schwinn_say(c, lmk, "before")
                _schwinn_hit(c, lmk, t)
                remove_blind(t, 3)

    # -------- WATCH YOUR BACK… (phase 1): target with 3+ Blind, removes 2 Blind --------
    wyb = "Watch Your Back…"
    if wyb in c.skills:
        for t in list(targets):
            if c.is_alive() and t.is_alive() and blind_count(t) >= 3:
                type_text(f"{c.name} uses {wyb}!")
                _schwinn_hit(c, wyb, t)
                remove_blind(t, 2)

    schwinn_flush_hit_sp(c)

# ----------- ???, THE BEAST TAMER (secret boss duo) -----------
WOLF         = "Scarlet Wolf"
ALPHA        = "Alpha Scarlet Wolf"
SANGUINE_MAX = 30
RITUAL       = "Vein Creation Ritual : Bluthund"
WAR_CRY      = "War Cry of Desire [Blood]"
BLOODY_HUNT  = "Bloody Hunt : Blutbad-Ansturm"
BLOOD_SHIELD = "Blood Shield : Guard"
ENTANGLING   = "Blood Floor : Entangling Form"
IMPALING     = "Blood Floor : Impaling Form"
CLASH_BEASTS = "Clash of the Beasts"

def is_tamer(c):
    return getattr(c, "name", None) == TAMER

def sanguine_count(c):
    return len(c.status.get("sanguine", []))

def sanguine_mult(c):
    return 1 + 0.05 * (sanguine_count(c) // 5)

def add_sanguine(c, n):
    if n <= 0:
        return
    got = apply_status(c, {"type": "sanguine", "value": 1, "duration": 999, "kind": "special", "stack": n}, silent=True)
    if got:
        type_text(f"{c.name} Sanguine Essence +{got} ({sanguine_count(c)}/{SANGUINE_MAX})")

def spend_sanguine(c, n):
    n = min(n, sanguine_count(c))
    if n > 0:
        del c.status["sanguine"][:n]
        if not c.status["sanguine"]:
            del c.status["sanguine"]
        type_text(f"{c.name} spends {n} Sanguine Essence ({sanguine_count(c)}/{SANGUINE_MAX})")
    return n

def schwinn_alive():
    return any(e.name == SCHWINN and e.is_alive() for e in enemies)

def living_wolves():
    return [e for e in enemies if e.is_alive() and e.name in (WOLF, ALPHA)]

def hunt_active(c):
    return c.hunt_unlocked and c.hunt_off <= 0 and any(w.is_alive() for w in c.summons)

def tamer_say(c, line):
    type_text(f"{c.name}: \u201c{line}\u201d")

# ---- wolves ----
def tamed_setup(w, tamer):
    w._tamed = True
    if w.name == WOLF:
        w.max_hp += 10; w.hp += 10; w.max_stg += 15; w.stg += 15
        w.stats["str"] = w.stats.get("str", 0) + 2
        w.stats["img"] = w.stats.get("img", 0) + 2
    elif w.name == ALPHA:
        w.max_hp += 10; w.hp += 10; w.max_stg += 10; w.stg += 10
        w.stats["str"] = w.stats.get("str", 0) + 3
        w.stats["img"] = w.stats.get("img", 0) + 3
        w.speed += 1; w.base_speed += 1
        apply_status(w, {"type": "accelerate", "value": 1, "duration": 1, "kind": "buff", "stack": 2}, silent=True)
    type_text(f"The Beast Tamer empowers {w.name}!")

def tamed_adjust(c, skill_name, skill):
    """The Beast Tamer: tamed wolves use upgraded versions of some skills."""
    if not getattr(c, "_tamed", False):
        return skill
    s = dict(skill)
    if skill_name == "Bite for Blood":
        s["scale"] = {"str": 1.5, "img": 1.5}
        s["effect"] = {"type": "bleed", "value": 4, "duration": 2, "kind": "dot", "stack": 4}
    elif c.name == ALPHA and skill_name == "Mark for Desire [Blood]":
        s["scale"] = {"str": 0.75, "img": 0.75}
        s["effect"] = {"type": "desire_acceleration", "value": 2, "duration": 2, "kind": "special", "stack": 2}
    elif c.name == ALPHA and skill_name == "Final Hunt : Bloodthirst Rush down":
        s["scale"] = {"str": 0.75, "img": 0.75}
        s["effect"] = [
            {"type": "bind", "value": 3, "duration": 2, "kind": "debuff"},
            {"type": "bleed", "value": 5, "duration": 3, "kind": "dot", "stack": 5},
            {"type": "desire_acceleration", "value": 2, "duration": 2, "kind": "special", "stack": 2},
        ]
    else:
        return skill
    return s

def force_wolf(c, skill_name, valid):
    """Force every living wolf to use one skill: free, ignores AP / SP cost / requirements."""
    for w in living_wolves():
        if not valid:
            break
        sk = tamed_adjust(w, skill_name, skills[normalize(skill_name)])
        w.used_skills_this_battle.add(skill_name)
        w.skill_history.append(skill_name)
        type_text(f"{c.name} forces {w.name} to use {skill_name}!")
        if skill_name == "Bite for Blood":
            t = ai_pick_target(w, valid, [], w.ai_profile)
            if t:
                apply_hit(w, t, sk)
                if t.is_alive():
                    apply_effects(t, sk.get("effect"))
        elif skill_name == "Blood Howl":
            w.add_sanity(sk.get("sanity_gain", 0))
            for t in valid:
                apply_effects(t, sk.get("effect"))
            sb = sk.get("self_buff")
            if sb:
                for st in sb["stat"]:
                    apply_temp_stat_buff(w, {"stat": st, "value": sb["value"], "duration": sb["duration"]}, show_log=False)
                type_text(f"{w.name} howls! +{sb['value']} {'/'.join(s.upper() for s in sb['stat'])} for {sb['duration']} turn(s)")

def tamer_summon(c):
    sk = skills[normalize(RITUAL)]
    c.ritual_uses += 1
    c.use_sanity(sk.get("sanity", 20))
    tamer_say(c, "Meet my creations! Scumbag\u2026")
    spent = spend_sanguine(c, min(15, sanguine_count(c)))
    p_alpha = 1.0 if spent >= 15 else (0.5 if spent >= 13 else 0.25)
    name = ALPHA if random.random() < p_alpha else WOLF
    w = spawn_enemy(name)
    tamed_setup(w, c)
    w.hp = max(1, int(w.max_hp * 0.65))     # summons start at 65% HP / STG (STG refills to max once staggered)
    w.stg = int(w.max_stg * 0.65)
    w._summoner = c
    for ln in ("enemies", "all_characters", "turn_order"):
        lst = globals().get(ln)
        if isinstance(lst, list) and w not in lst:
            lst.append(w)
    c.summons.append(w)
    type_text(f"{w.name} joins the battle! HP {w.hp}/{w.max_hp}  STG {w.stg}/{w.max_stg}")
    if not c.hunt_unlocked:
        c.hunt_unlocked = True
        type_text("The Hunt of Blood Red Night begins! New skills unlocked.")

# ---- reactive: You Bloody Hell / Blood Shield ----
def tamer_try_dodge(c, attacker):
    if getattr(c, "counters_left", 0) <= 0 or attacker.get_speed() <= c.get_speed():
        return False
    if random.random() >= 1 / 3:
        return False
    c.counters_left -= 1
    type_text(f"{c.name} dodged the attack! (You Bloody Hell)")
    tamer_say(c, "Huh? Ya dickheads are faster than I thought.")
    return True

def tamer_autocounter(c, attacker):
    if c.counters_left <= 0 or not attacker.is_alive():
        return
    c.counters_left -= 1
    sk = skills[normalize("You Bloody Hell")]
    type_text(f"{c.name} counters with You Bloody Hell!")
    tamer_say(c, "Don't you dare! Hahah!")
    info = attacker.take_damage(calculate_damage(c, sk), attacker=c, is_counter=True)
    dmg_text(attacker.name, info, attacker)
    c.add_sanity(sk.get("sanity_gain", 0))
    if attacker.is_alive() and not (info.get("dodged") or info.get("missed")):
        trigger_passive("on_attack_hit", c, attacker)     # The Bleeder [Adept]
    c._sang_pending = False
    add_sanguine(c, 2)                                    # the skill's own gain
    add_sanguine(c, 2)                                    # Blood Manifester

def tamer_blood_shield_hit(c, attacker):
    if schwinn_alive():
        tamer_say(c, "What do you think you're doing, boy!?")
    if attacker is not None and attacker.is_alive():
        apply_status(attacker, {"type": "bleed", "value": 2, "duration": 0, "kind": "dot", "stack": 2}, silent=True)
        type_text(f"{attacker.name} is cut by Blood Shield: Bleed 2/0")
    add_sanguine(c, 3)

# ---- turn flow ----
def tamer_flush(c):
    if getattr(c, "_sang_pending", False):
        c._sang_pending = False
        add_sanguine(c, 2)                                # Blood Manifester

def tamer_turn_start(c):
    c._acts = 0
    c.blood_shield_active = False
    c.is_guarding = False
    if c.overturn_off > 0:
        c.overturn_actions = 0
        type_text(f"{c.name}'s Overturn I is disabled ({c.overturn_off} turn(s) left)")
    if c.hunt_off > 0:
        type_text(f"The Hunt of Blood Red Night is disabled ({c.hunt_off} turn(s) left)")
    c.counters_left = 1 + c.overturn_actions
    if c.sanity >= 55:
        apply_status(c, {"type": "atkup", "value": 1, "duration": 1, "kind": "buff", "stack": 2}, silent=True)
        type_text(f"{c.name} Hot-Blooded: +2 ATKUP")
    if c.sanity <= 20:
        apply_status(c, {"type": "atkdown", "value": 1, "duration": 3, "kind": "debuff", "stack": 1}, silent=True)
        type_text(f"{c.name} Hidden Regret: +1 ATKDOWN for 3 turns")

def tamer_bleeder_heal(c):
    n = getattr(c, "bleed_applied", 0)
    c.bleed_applied = 0
    if n > 0 and c.is_alive():
        amt = max(1, int(c.max_hp * n / 100))
        c.heal(amt)
        type_text(f"{c.name} The Bleeder: +{amt} HP ({n}% of max) ({c.hp}/{c.max_hp})")

def tamer_choose(c, first_action, allow_free):
    san = c.sanity
    sg = sanguine_count(c)
    # 1) forced Bloody Hunt: the turn after War Cry, as the FIRST action
    if c.war_cry_ready_turn >= 0:
        if c.turn_counter > c.war_cry_ready_turn:
            c.war_cry_ready_turn = -1
        elif c.turn_counter == c.war_cry_ready_turn and first_action:
            if san >= 45:
                return BLOODY_HUNT
            c.war_cry_ready_turn = -1                      # SP too low: the combo fizzles
    # 2) ritual has priority once Schwinn is dead
    if not schwinn_alive() and c.ritual_uses < 2 and sg >= 10:
        return RITUAL
    # 3) Hunt of Blood Red Night skills have priority while it is active
    if hunt_active(c):
        if san >= 36 and c.war_cry_ready_turn < 0 and not getattr(c, "_war_cry_this_turn", False):
            return WAR_CRY
        if san >= 15:
            return CLASH_BEASTS
    # 4) normal skill set
    opts = []
    if allow_free:
        opts.append(("Clash", 6 if sg < 4 else 3))
    if sg >= 4 and san >= 15:
        opts.append((IMPALING, 4))
    if sg >= 3 and san >= 10:
        if schwinn_alive():
            if random.random() < 0.20:
                return ENTANGLING
        else:
            opts.append((ENTANGLING, 2))
    opts.append(("Guard", 1.5 if c.hp < c.max_hp * 0.4 else 1))
    pick = random.choices([o[0] for o in opts], weights=[o[1] for o in opts])[0]
    if pick == "Guard" and sg >= 2 and (not schwinn_alive() or random.random() < 0.70):
        return BLOOD_SHIELD
    return pick

def _tamer_hit(c, sk, chosen):
    landed = False
    for t in chosen:
        if not c.is_alive():
            break
        apply_hit(c, t, sk)
        if not getattr(t, "_evaded", False):
            landed = True
        if t.is_alive():
            apply_effects(t, sk.get("effect"))
    return landed

def tamer_do(c, name, valid):
    """Runs one skill. Returns True if it ends the turn."""
    sk = skills.get(normalize(name), {})
    c.used_skills_this_battle.add(name)
    c.skill_history.append(name)
    if name == "Guard":
        type_text(f"{c.name} uses Guard!")
        c.is_guarding = True
        return False
    type_text(f"{c.name} uses {name}!")
    if name == "Clash":
        c.add_sanity(sk.get("sanity_gain", 0))
        t = ai_pick_target(c, valid, [], c.ai_profile)
        _tamer_hit(c, sk, [t])
        apply_status(c, {"type": "atkup", "value": 1, "duration": 2, "kind": "buff", "stack": 1}, silent=True)
        type_text(f"{c.name} gains 1 ATKUP")
        add_sanguine(c, 2)
    elif name == BLOOD_SHIELD:
        c.use_sanity(sk.get("sanity", 5))
        spend_sanguine(c, sk.get("spend_sanguine", 2))
        c.blood_shield_active = True
        c.is_guarding = True
        type_text(f"{c.name} raises a Blood Shield! (x0.65 damage, attackers bleed)")
    elif name in (ENTANGLING, IMPALING):
        c.use_sanity(sk.get("sanity", 0))
        spend_sanguine(c, sk.get("spend_sanguine", 0))
        _tamer_hit(c, sk, random.sample(valid, min(3, len(valid))))
        add_sanguine(c, 2)
    elif name == CLASH_BEASTS:
        c.use_sanity(sk.get("sanity", 15))
        _tamer_hit(c, sk, random.sample(valid, min(3, len(valid))))
        add_sanguine(c, 6)
        force_wolf(c, "Bite for Blood", get_valid_targets(valid))
    elif name == WAR_CRY:
        c.add_sanity(sk.get("sanity_gain", 15))
        tamer_say(c, "Baby, I\u2019m preying on you tonight\u2026Hahahah\u2026")
        force_wolf(c, "Blood Howl", valid)
        apply_effects(c, sk.get("self_effect"))
        c.war_cry_ready_turn = c.turn_counter + 1
        c._war_cry_this_turn = True
    elif name == RITUAL:
        tamer_summon(c)
    elif name == BLOODY_HUNT:
        c.use_sanity(sk.get("sanity", 40))
        tamer_say(c, "FUCK THIS SHIT! IMA USE MY ULTIMATE MOVE!")
        tamer_say(c, "TAKE THIS YOU DOGSHIT!!!")
        landed = _tamer_hit(c, sk, list(valid))
        add_sanguine(c, 15)
        c.war_cry_ready_turn = -1
        if landed:
            tamer_say(c, "How is it? The taste of my revenge\u2026")
            c.overturn_off = 5
            c.hunt_off = 5
            c._skip_dec = True
            apply_status(c, {"type": "fragile", "value": 1, "duration": 99, "kind": "debuff", "stack": 3, "keep_duration": True}, silent=True)
            type_text(f"{c.name} gains 3 Fragile for 99 turns (penalty)")
            for w in living_wolves():
                w.stg = 0
                w.stg_broken = True
                w.stun_state = 1
                w.stagger_count += 1
                type_text(f"{w.name} is staggered by the Blutbad-Ansturm!")
        return True
    return False

def tamer_act(c, targets, allies):
    valid = get_valid_targets(targets)
    if not valid or not c.is_alive():
        grant_overturn_extra_action(c, targets, allies)
        return
    first = c._acts == 0
    name = tamer_choose(c, first, True)
    if name == "Clash":                       # ACT 0: free, then a normal action follows
        tamer_do(c, name, valid)
        tamer_flush(c)
        valid = get_valid_targets(targets)
        if not valid or not c.is_alive():
            grant_overturn_extra_action(c, targets, allies)
            return
        name = tamer_choose(c, first, False)
    ended = tamer_do(c, name, valid)
    c._acts += 1
    tamer_flush(c)
    if ended:
        c.overturn_actions = 0
    grant_overturn_extra_action(c, targets, allies)

def tamer_turn(c, targets, allies):
    global BLEED_SRC
    outer = getattr(c, "_ai_depth", 0) == 0
    c._ai_depth = getattr(c, "_ai_depth", 0) + 1
    try:
        if outer:
            BLEED_SRC = c
            c.bleed_applied = 0
            c._evaded = False
            c._sang_pending = False
            c._war_cry_this_turn = False
            tamer_turn_start(c)
        tamer_act(c, targets, allies)
    finally:
        c._ai_depth -= 1
        if outer:
            BLEED_SRC = None
            tamer_bleeder_heal(c)
            if c._skip_dec:
                c._skip_dec = False
            else:
                c.overturn_off = max(0, c.overturn_off - 1)
                c.hunt_off = max(0, c.hunt_off - 1)

def grant_overturn_extra_action(character, targets, allies):
    """Called after ANY action resolves (including Focus/Guard/heal/no-valid-target)
    so Overturn's extra actions aren't silently dropped when a non-attack action is chosen."""
    if is_schwinn(character):      # action boundary: hit SP, then any auto-skill whose condition is now met
        schwinn_flush_hit_sp(character)
        schwinn_auto_skills(character, targets, allies)
    if getattr(character, "overturn_actions", 0) > 0:
        LOG.flush()          # statuses + damage summary first, Enter, THEN the overturn begins
        character.overturn_actions -= 1
        type_text(f"{character.name} OVERTURN! {character.overturn_actions + 1} extra action(s) remaining!")
        enemy_ai_turn(character, targets, allies)

def enemy_ai_turn(character, targets, allies):
    global BLEED_SRC
    if is_tamer(character):
        return tamer_turn(character, targets, allies)
    if not is_schwinn(character):
        return _enemy_ai_turn_inner(character, targets, allies)

    outer = getattr(character, "_ai_depth", 0) == 0       # Overturn extra actions re-enter this function
    character._ai_depth = getattr(character, "_ai_depth", 0) + 1
    try:
        if outer:
            BLEED_SRC = character
            character.bleed_applied = 0
            character._evaded = False
            character._sp_hit_pending = False
            schwinn_sp_turn(character)                    # Darkness-Seal / Bloodthirst Desire II: SP drain, once per turn
        schwinn_check_phase(character)
        schwinn_auto_skills(character, targets, allies)
        if character.is_alive():
            _enemy_ai_turn_inner(character, targets, allies)
    finally:
        character._ai_depth -= 1
        if outer:
            BLEED_SRC = None
            schwinn_bleeder_heal(character)               # The Bleeder: heal = bleed potency applied this turn


def _enemy_ai_turn_inner(character, targets, allies):
    # -------- TRIGGER PASSIVES ON TURN START --------
    trigger_passive("on_turn_start", character)

    # -------- MAXIMUM CHAOS TERRAIN DISTORTION --------
    has_distortion = any(
        ptype(p) == "Maximum_Chaos_Terrain_Distortion"
        for p in (character.passives if isinstance(character.passives, list) else [])
    )

    if has_distortion and not character.phase_transformed:
        hp_ratio = character.hp / character.max_hp
        if hp_ratio < 0.55 or character.stagger_count >= 2:
            transform_text(f"\n{'='*40}")
            transform_text("MAXIMUM CHAOS TERRAIN DISTORTION!")
            transform_text(f"{'='*40}")
            # load Reflection Form preset
            reflection = enemy_presets["Chaos Core : Reflection of The Culprit"]

            old_name = character.name
            character.name = "Chaos Core : Reflection of The Culprit"

            # keep current HP
            character.skills   = reflection["skills"][:]
            character.passives = [dict(p) for p in reflection.get("passives", [])]

            # the new passive list contains Fractured_Core_Damaged_Reflection, which applies the 2 Fragile
            transform_text(f"{old_name} transforms into {character.name}!")
            apply_fractured_core(character)

            character.phase_transformed = True

            # update overturn to II
            character.overturn_actions = 2

            return   # skip this turn, act next turn in new form

    # -------- SACRIFICE SELF PENALTY (next turn) --------
    if getattr(character, "pending_self_vulnerable", False):
        apply_status(character, {"type": "fragile", "value": 1, "duration": 1, "kind": "debuff", "stack": 10}, silent=True)
        type_text(f"{character.name} Sacrifice Penalty: 10 Vulnerable applied to self!")
        character.pending_self_vulnerable = False

    # -------- ROOTS OF ITS OWN (use first, once per battle) --------
    roots_skill = "Roots of its own"
    if roots_skill in character.skills and not character.roots_used:
        type_text(f"{character.name} uses {roots_skill}!")
        character.their_sacrifice_active = True
        # register passive so on_attack_hit actually applies Bleed+Bind (preset has no such entry)
        if not any(ptype(p) == "Their_Sacrifice_Active" for p in character.passives):
            character.passives.append({"type": "Their_Sacrifice_Active"})
        # apply Their Sacrifice buff (+2 Haste, +2 ATKUP, 5 turns)
        apply_status_batch(character, [
            {"type": "haste", "value": 1, "duration": 5, "kind": "buff", "stack": 2},
            {"type": "atkup", "value": 1, "duration": 5, "kind": "buff", "stack": 2}
        ])
        character.roots_used = True
        character.use_sanity(10)
        type_text(f"{character.name} Their Sacrifice: +2 Haste +2 ATKUP for 5 turns! Every attack now inflicts Bleed+Bind!")
        return

    # -------- ONLY THE TWISTED REMAINS AUTO-TRIGGER --------
    twisted_skill = "Only The Twisted Remains"
    has_twisted = twisted_skill in character.skills
    twisted_ready = character.sanity <= -35

    if has_twisted and twisted_ready and not character.twisted_remains_used:
        character.twisted_remains_used = True   # FIX: once per battle (it repeated every turn)
        type_text(f"{character.name} Only The Twisted Remains!")

        skill = skills[normalize(twisted_skill)]

        for t in targets:
            # IMG damage
            dmg = int(character.stats.get("img", 0))
            dmg_info = t.take_damage(dmg, attacker=character)
            dmg_text(t.name, dmg_info, t)

            # 5 Vulnerable + Sanity Drain 2 turns
            apply_status(t, {"type": "fragile", "value": 1, "duration": 5, "kind": "debuff", "stack": 5})
            apply_status(t, {"type": "sanity_drain", "value": 1, "duration": 2, "kind": "dot"})

            # Bleed bonus if target has bleed
            if "bleed" in t.status:
                apply_status(t, {"type": "bleed", "value": 3, "duration": 1, "kind": "dot", "stack": 1})
                type_text(f"{t.name} has Bleed! +Bleed 3/1 bonus!")
            
        return

    # -------- CORPSE CONSUMING AUTO-TRIGGER --------
    consume_skill = "Corpse Consuming"
    has_consume = consume_skill in character.skills

    if has_consume and getattr(character, "corpse_consuming_ready", False):
        type_text(f"💀 {character.name} CORPSE CONSUMING!")

        # spend all AP
        character.ap = 0
        character.sanity -= 30

        # stat boosts
        character.max_hp  += 20
        character.hp       = min(character.hp + 20, character.max_hp)
        character.stats["str"]   = character.stats.get("str", 0) + 4
        character.stats["img"]   = character.stats.get("img", 0) + 3
        character.speed   += 2
        character.base_speed += 2   # FIX: get_speed() reads base_speed
        character.max_ap  += 1
        character.ap       = character.max_ap

        character.corpse_consuming_ready = False

        type_text(f"{character.name} devours the Corrupted Corpse!")
        type_text(f"+20 HP | +4 STR | +3 IMG | +2 SPD | +1 AP")
        type_text(f"New stats → HP: {character.hp}/{character.max_hp} | STR: {character.stats['str']} | IMG: {character.stats['img']} | SPD: {character.speed}")
        return

    # -------- SACRIFICE AUTO-TRIGGER --------
    sacrifice_skill = "Sacrifice to The Culprit : [Twisted Remain]"
    has_sacrifice = sacrifice_skill in character.skills
    sacrifice_ready = character.sanity <= -50

    if has_sacrifice and sacrifice_ready and not getattr(character, "twisted_sacrifice_used", False):
        type_text(f"💀 {character.name} SACRIFICE TO THE CULPRIT!")

        # spend ALL SAN and AP
        type_text(f"{character.name} expends all SAN ({character.sanity}) and AP ({character.ap})!")
        character.sanity = 0
        character.ap = 0

        # +5 ATKUP to self this turn
        apply_status(character, {"type": "atkup", "value": 1, "duration": 1, "kind": "buff", "stack": 5}, silent=True)
        type_text(f"{character.name} ATKUP +5 this turn!")

        # pick target
        valid = get_valid_targets(targets)
        if valid:
            target = ai_pick_target(character, valid, [], character.ai_profile)

            # deal STR damage
            dmg = calculate_damage(character, skills[normalize(sacrifice_skill)])
            dmg_info = target.take_damage(dmg, attacker=character)
            dmg_text(target.name, dmg_info, target)
            
            # 2 Vulnerable to target
            apply_status(target, {"type": "fragile", "value": 1, "duration": 2, "kind": "debuff", "stack": 2})

            # schedule 10 Vulnerable to self next turn
            character.pending_self_vulnerable = True

        character.twisted_sacrifice_used = True
        return

    # -------- SACRIFICE AUTO-TRIGGER --------
    sacrifice_skill = "Sacrifice for The Culprit : [Corrupted Corpse]"
    has_sacrifice = sacrifice_skill in character.skills
    sacrifice_ready = character.sanity <= -50

    if has_sacrifice and sacrifice_ready:
        type_text(f"💀 {character.name} SACRIFICE FOR THE CULPRIT!")
        type_text(f"{character.name} self-destructs!")

        # -------- CALCULATE DAMAGE --------
        base_dmg = character.stats.get("str", 0) + character.stats.get("img", 0)
        remaining_hp_dmg = int(character.hp * 0.75)
        total_dmg = base_dmg + remaining_hp_dmg

        type_text(f"{character.name} Sacrifice: ({base_dmg} STR+IMG) + ({remaining_hp_dmg} from remaining HP) = {total_dmg} total!")

        # -------- DEAL DAMAGE + SP DRAIN TO ALL ENEMIES --------
        for t in targets:
            dmg_info = t.take_damage(total_dmg, attacker=character)
            t.sanity -= 15
            dmg_text(t.name, dmg_info, t)
            check_panic(t)

        # -------- SELF KILL --------
        character.hp = 0
        type_text(f"{character.name} has fallen...")
        return
    
    # -------- REFLECTION FORM AUTO-SKILLS --------
    is_reflection = "Apertura de la Masacre : Realizar" in character.skills

    if is_reflection:

        # -------- APERTURA (use first, once per battle) --------
        if not character.apertura_used and "Apertura de la Masacre : Realizar" in character.skills:
            skill_name = "Apertura de la Masacre : Realizar"
            type_text(f"{character.name} uses {skill_name}!")
            say("apertura_opening", speaker=character.name)

            valid = get_valid_targets(targets)
            if valid:
                target = ai_pick_target(character, valid, [], character.ai_profile)
                apply_hit(character, target, skills.get(normalize(skill_name)))

                # 5/5 Accelerate to self
                apply_status(character, {"type": "accelerate", "value": 1, "duration": 5, "kind": "buff", "stack": 5}, silent=True)
                type_text(f"{character.name} Accelerate 5/5!")

            character.apertura_used = True
            character.use_sanity(0)
            return
        

        # -------- ELLAS SANGRE (once, HP < 40%) --------
        if not character.ellas_sangre_used and character.hp / character.max_hp < 0.40:
            type_text(f"{character.name} uses Ellas Sangre, Yo la Consumo!")
            say("ellas_sangre", speaker=character.name)

            heal = int(character.max_hp * 0.20)
            character.hp = min(character.hp + heal, character.max_hp)
            type_text(f"{character.name} healed +{heal} HP ({character.hp}/{character.max_hp})")

            # +2 ATKUP, 1/0 Accelerate
            apply_status_batch(character, [
                {"type": "atkup", "value": 1, "duration": 99, "kind": "buff", "stack": 2},
                {"type": "accelerate", "value": 1, "duration": 0, "kind": "buff", "stack": 1}
            ])

            character.ellas_sangre_used = True
            character.add_sanity(20)
            return

        # -------- MASSACRE CLIMAX (once, Tu Sentencia >= 2) --------
        if not character.massacre_climax_used and character.tu_sentencia_count >= 2:
            type_text(f"{character.name} uses Massacre Climax: Juego de rapiere diabolico!")
            character.sanity = 0   # spend ALL SAN

            for t in targets:
                # check Corrupted Nature >= 3
                cn_count = len(t.status.get("corrupted_nature", []))
                if cn_count >= 3:
                    hit_skill = {"scale": {"str": 1.0, "img": 1.0}, "my_own_judgement": 2}
                else:
                    hit_skill = {"scale": {"str": 0.8, "img": 0.8}, "my_own_judgement": 5}

                apply_hit(character, t, hit_skill)

            character.massacre_climax_used = True
            return

        # -------- MASACRE FINAL (kills>=2, tu_sentencia>=1, cortes>=1, AFTER Massacre Climax) --------
        masacre_ready = (
            character.massacre_climax_used and
            character.players_killed >= 2 and
            character.tu_sentencia_count >= 1 and
            character.cortes_count >= 1 and
            not getattr(character, "masacre_final_used", False)
        )
        if masacre_ready:
            type_text(f"{character.name} uses Masacre Final: El movimiento de conclusion!")
            character.add_sanity(50)

            for t in targets:
                hit_skill = {
                    "scale": {"str": 1.0, "img": 1.0},
                    "my_own_judgement": 6,
                    "effect": {"type": "bleed", "value": 6, "duration": 6, "kind": "dot", "stack": 6}
                }
                apply_hit(character, t, hit_skill)
                apply_effects(t, hit_skill["effect"])

            character.masacre_final_used = True
            return

    profile = character.ai_profile
    hp_ratio = character.hp / character.max_hp


    
    # # -------- FLAVOR TEXT ON SITUATION --------
    # if hp_ratio < 0.3:
    #     ai_flavor_text(character, "low_hp")
    # else:
    #     ai_flavor_text(character, "default")

    # -------- PICK SKILL --------

    available = ai_pick_skill(character, targets)

    if not available:
        type_text(f"{character.name} has no available skills!")
        return

    skill_name, skill = ai_pick_weighted_skill(available, character, targets, profile)

    character.used_skills_this_battle.add(skill_name)
    character.skill_history.append(skill_name)    # ← ADD

    skill = tamed_adjust(character, skill_name, skill)
    type_text(f"{character.name} uses {skill_name}!")
    if is_schwinn(character):
        schwinn_say(character, skill_name, "before")

    character.use_sanity(skill.get("sanity", 0))

    # -------- FOCUS --------
    if skill_name == "Focus":
        character.add_sanity(10)
        type_text(f"{character.name} focuses! +10 SP ({character.sanity}/{character.max_sanity})")
        grant_overturn_extra_action(character, targets, allies)
        return

    # -------- GUARD --------
    elif skill_name == "Guard":
        character.is_guarding = True
        type_text(f"{character.name} is guarding!")
        grant_overturn_extra_action(character, targets, allies)
        return

    # -------- SUPPORT: heal ally --------
    if profile == "support" and allies:
        weakest_ally = min(allies, key=lambda a: a.hp / a.max_hp)
        if weakest_ally.hp / weakest_ally.max_hp < 0.5:
            heal = int(character.stats.get("str", 5) * 0.5)
            weakest_ally.heal(heal)
            type_text(f"{character.name} supports {weakest_ally.name}! (+{heal} HP)")
            grant_overturn_extra_action(character, targets, allies)
            return
    elif skill.get("type") == "heal_ally":
        if not allies:
            type_text(f"{character.name} has no allies to heal!")
            grant_overturn_extra_action(character, targets, allies)
            return

        target   = min(allies, key=lambda a: a.hp / a.max_hp)
        heal_hp  = skill.get("healHP", 0)
        heal_stg = skill.get("healSTG", 0)

        target.hp  = min(target.hp  + heal_hp,  target.max_hp)
        target.stg = min(target.stg + heal_stg, target.max_stg)

        type_text(f"{character.name} heals {target.name}! (+{heal_hp} HP, +{heal_stg} STG) | HP: {target.hp}/{target.max_hp} | STG: {target.stg}/{target.max_stg}")

    # -------- FINAL HUNT SPECIAL HANDLING --------
    if skill.get("once_per_battle"):
        character.final_hunt_used = True
        type_text(f"💀 {character.name} unleashes FINAL HUNT!")

        # spend ALL remaining SAN and AP
        type_text(f"{character.name} expends all remaining SAN ({character.sanity}) and AP ({character.ap})!")
        character.sanity = 0
        character.ap = 0

        # AOE×3 targeting
        count = min(3, len(targets))
        chosen = random.sample(targets, count)

        for t in chosen:
            apply_hit(character, t, skill)

            # apply all effects
            apply_effects(t, skill.get("effect"))

        return   # skip generic dispatch, already resolved above

    # -------- SINGLE --------
    if skill.get("type") == "single":
        target = ai_pick_target(character, targets, allies, profile)
        if not target:
            grant_overturn_extra_action(character, targets, allies)
            return

        skill = schwinn_adjust(character, skill_name, skill, target)
        apply_hit(character, target, skill)

        apply_effects(target, skill.get("effect"))
        try_skill_stun(character, target, skill)

        # -------- EMPUJE DE RAICES FOLLOW-UP --------
        if skill_name == "Empuje de raices" and target:
            cn_count = len(target.status.get("corrupted_nature", []))
            if cn_count >= 3:
                type_text(f"{target.name} has {cn_count} Corrupted Nature! Follow-up: Cortes Extendidos!")
                cortes = skills.get(normalize("Cortes Extendidos"))
                if cortes:
                    apply_hit(character, target, cortes)
                    apply_effects(target, cortes.get("effect"))
                    character.add_sanity(10)
                    character.cortes_count += 1
                    say("cortes_not_yet", speaker=character.name)

    # -------- AOE --------
    elif skill.get("type") in ("aoe", "aoe_all"):
        for t in targets:
            if "scale" in skill:                    # ← only show damage if scale exists
                apply_hit(character, t, skill)

            apply_effects(t, skill.get("effect"))


    # -------- AOE 3 --------
    elif skill.get("type") == "aoe_3":
        # -------- SELF DAMAGE IF self_damage_percent --------
        if "self_damage_percent" in skill:
            self_dmg = int(character.max_hp * skill["self_damage_percent"])
            character.hp = max(0, character.hp - self_dmg)
            type_text(f"{character.name} rips itself! -{self_dmg} HP ({character.hp}/{character.max_hp})")
    
        count = min(3, len(targets))
        chosen = random.sample(targets, count)
        type_text(f"{character.name} hits {count} targets!")

        for t in chosen:
            apply_hit(character, t, skill)

            apply_effects(t, skill.get("effect"))

    schwinn_post(character, skill_name, targets)

    # -------- OVERTURN EXTRA ACTIONS (grant AFTER this action resolves) --------
    grant_overturn_extra_action(character, targets, allies)

# ----------- EQUIPMENT -----------

def item_skill_list(item):
    """Skills an equipment item grants. Accepts "skills": [..] or "skills": "Name" (a bare string used to be
    split into single letters) and the singular key "skill"."""
    raw = item.get("skills", item.get("skill", []))
    if isinstance(raw, str):
        raw = [raw]
    return [str(s) for s in raw if s]


def equip_item(character, item_name):
    if item_name not in character.equipment_inventory:
        print("Item not found!")
        return

    item = character.equipment_inventory[item_name]
    slot = item.get("slot")

    # FIX: item without a valid slot would crash on character.equipment[slot]
    if slot not in character.equipment:
        print(f"{item_name} has no valid slot - cannot equip")
        return

    # -------- UNEQUIP FIRST IF SLOT IS TAKEN --------
    if character.equipment[slot] is not None:
        unequip_item(character, slot)

    # -------- APPLY STAT BONUSES --------
    for stat in ("str", "img", "phy", "con", "dex", "inte", "wis", "cha", "stg"):
        if stat in item:
            if stat == "stg":
                character.max_stg += item["stg"]
                character.stg = min(character.stg + item["stg"], character.max_stg)
            else:
                character.stats[stat] = character.stats.get(stat, 0) + item[stat]
            type_text(f"{character.name} {stat.upper()} +{item[stat]}")

    # -------- ADD SKILLS --------
    # skill_grants[skill] = slots that grant it. A skill the character already knew natively is never
    # recorded here, so unequipping the item can never take it away.
    grants = character.__dict__.setdefault("skill_grants", {})
    for skill in item_skill_list(item):
        if normalize(skill) not in skills:
            type_text(f"WARNING: {item_name} grants '{skill}' but it is not defined in skills.json!")
        if skill in grants and skill in character.skills:   # another equipped item already grants it
            if slot not in grants[skill]:
                grants[skill].append(slot)
        elif skill not in character.skills:
            character.skills.append(skill)
            if skill not in character.base_skills:
                character.base_skills.append(skill)
            grants[skill] = [slot]
            type_text(f"{character.name} learned {skill}!")

    # -------- APPLY ARTIFACT EFFECTS --------
    if "effect" in item:
        e = item["effect"]
        if e["type"] == "sanity_regen":
            character.max_sanity += e["value"]
            character.sanity = min(character.sanity + e["value"], character.max_sanity)
            type_text(f"{character.name} Max Sanity +{e['value']}")
        elif e["type"] == "hp_bonus":
            character.max_hp += e["value"]
            character.hp = min(character.hp + e["value"], character.max_hp)
            type_text(f"{character.name} Max HP +{e['value']}")

    # -------- MARK AS EQUIPPED --------
    character.equipment[slot] = item_name
    type_text(f"{character.name} equipped {item_name}!")

    # -------- ADD PASSIVES --------
    for passive in item.get("passives", []):
        if passive not in character.passives:
            character.passives.append(passive)
            display = passive['type'].replace("_", " ")
            type_text(f"{character.name} gained passive: {display}!")


def sync_equipment_skills(character):
    """Safety net: every skill granted by an EQUIPPED item must be in the character's skill list.
    (A skill could go missing, e.g. a stale skill_grants entry, a transform, or a loaded save.)"""
    eq = getattr(character, "equipment", None) or {}
    inv = getattr(character, "equipment_inventory", None) or {}
    grants = character.__dict__.setdefault("skill_grants", {})
    for slot, name in eq.items():
        item = inv.get(name) if name else None
        if not item:
            continue
        for skill in item_skill_list(item):
            if skill not in character.base_skills:
                character.base_skills.append(skill)
            if not getattr(character, "is_transformed", False) and skill not in character.skills:
                character.skills.append(skill)
            holders = grants.setdefault(skill, [])
            if slot not in holders:
                holders.append(slot)


def unequip_item(character, slot):
    item_name = character.equipment[slot]

    if item_name is None:
        print("Nothing equipped in that slot!")
        return

    item = character.equipment_inventory[item_name]

    # -------- REMOVE STAT BONUSES --------
    for stat in ("str", "img", "phy", "con", "dex", "inte", "wis", "cha", "stg"):
        if stat in item:
            if stat == "stg":
                character.max_stg -= item["stg"]
                character.stg = min(character.stg, character.max_stg)
            else:
                character.stats[stat] = character.stats.get(stat, 0) - item[stat]

    # -------- REMOVE SKILLS (only the ones this item really granted) --------
    grants = character.__dict__.setdefault("skill_grants", {})
    for skill in item_skill_list(item):
        holders = grants.get(skill)
        if not holders or slot not in holders:
            continue                              # native skill, or never granted by this slot
        holders.remove(slot)
        if holders:
            continue                              # another equipped item still grants it
        del grants[skill]
        if skill in character.skills:
            character.skills.remove(skill)
        if skill in character.base_skills:
            character.base_skills.remove(skill)
        type_text(f"{character.name} lost skill {skill}!")

    # -------- REMOVE ARTIFACT EFFECTS --------
    if "effect" in item:
        e = item["effect"]
        if e["type"] == "sanity_regen":
            character.max_sanity -= e["value"]
            character.sanity = min(character.sanity, character.max_sanity)
        elif e["type"] == "hp_bonus":
            character.max_hp -= e["value"]
            character.hp = min(character.hp, character.max_hp)

    character.equipment[slot] = None
    type_text(f"{character.name} unequipped {item_name}!")

    # -------- REMOVE PASSIVES --------
    for passive in item.get("passives", []):
        if passive in character.passives:
            character.passives.remove(passive)
            display = passive['type'].replace("_", " ")
            type_text(f"{character.name} lost passive: {display}!")


def equipment_screen(p):
    while True:
        print(f"\n─── {p.name} EQUIPMENT ───")

        # -------- CURRENT EQUIPMENT --------
        print(f"\n  [Equipped]")
        slots = list(p.equipment.items())
        for i, (slot, item_name) in enumerate(slots, 1):
            print(f"  {i}. {slot.upper():8} : {item_name or '---'}")

        # -------- AVAILABLE TO EQUIP --------
        available = [
            name for name, item in p.equipment_inventory.items()
            if p.equipment.get(item.get("slot")) != name
        ]

        print(f"\n  [Available to Equip]")
        if not available:
            print("  None")
        else:
            stat_labels = {"str": "STR", "img": "IMG", "stg": "STG", "phy": "PHY",
                           "con": "CON", "dex": "DEX", "inte": "INT", "wis": "WIS", "cha": "CHA"}

            for i, name in enumerate(available, 1):
                item = p.equipment_inventory[name]
                slot = item.get("slot", "?")

                # only show real stat bonuses
                bonuses = ", ".join(
                    f"+{item[k]} {label}"
                    for k, label in stat_labels.items()
                    if k in item
                )
                passive_preview = ", ".join(
                    pas.get("type", "").replace("_", " ")
                    for pas in item.get("passives", [])
                )
                skills_preview  = ", ".join(item_skill_list(item))

                print(f"\n  E{i}. {name}")
                print(f"       Slot    : {slot.upper()}")
                if bonuses:
                    print(f"       Stats   : {bonuses}")
                if passive_preview:
                    print(f"       Passives: {passive_preview}")
                if skills_preview:
                    print(f"       Skills  : {skills_preview}")

        print(f"\n  To equip   : E1, E2...")
        print(f"  To unequip : U1, U2... (matches slot numbers above)")
        print(f"  I. Inspect item")
        print(f"  0. Back")

        choice = input("\n> ").strip().upper()

        if choice == "0":
            return

        elif choice == "I":
            inspect_item_menu(p)

        elif choice.startswith("E") and choice[1:].isdigit():
            idx = int(choice[1:]) - 1
            if idx < 0 or idx >= len(available):
                print("Invalid choice!")
                continue
            equip_item(p, available[idx])

        elif choice.startswith("U") and choice[1:].isdigit():
            idx = int(choice[1:]) - 1
            if idx < 0 or idx >= len(slots):
                print("Invalid choice!")
                continue
            slot = slots[idx][0]
            if p.equipment[slot] is None:
                print(f"Nothing equipped in {slot} slot!")
            else:
                unequip_item(p, slot)

        else:
            print("Invalid choice!")

def show_party_inventory():
    print("\n─── PARTY INVENTORY ───")
    print(f"\n  [Currency]")
    print(f"  Gold   : {party_inventory['gold']} G")
    print(f"  Credit : {party_inventory['credit']} CR")

    print(f"\n  [Equipment]")
    if party_inventory["equipment"]:
        for name in party_inventory["equipment"]:
            print(f"  - {name}")
    else:
        print("  None.")

    print(f"\n  [Consumables]")
    if party_inventory["consumables"]:
        for name, qty in party_inventory["consumables"].items():
            print(f"  - {name} x{qty}")
    else:
        print("  None.")

    print(f"\n  [Misc Items]")
    if party_inventory["misc"]:
        for name, data in party_inventory["misc"].items():
            print(f"  - {name} x{data.get('qty', 1)}")
    else:
        print("  None.")

def transfer_screen(p):
    while True:
        print(f"\n─── TRANSFER ───")
        print(f"  {p.name} ↔ Party Inventory")
        print(f"\n  1. Character → Party")
        print(f"  2. Party → Character")
        print(f"  0. Back")

        choice = input("\n> ").strip()

        if choice == "0":
            return
        elif choice == "1":
            transfer_to_party(p)
        elif choice == "2":
            transfer_to_character(p)
        else:
            print("Invalid choice!")


def transfer_to_party(p):
    while True:
        print(f"\n─── {p.name} → Party ───")
        print("  1. Equipment")
        print("  2. Consumable")
        print("  3. Misc Item")
        print("  4. Gold")
        print("  5. Credit")
        print("  0. Back")

        c = input("\n> ").strip()

        if c == "0":
            return

        # -------- EQUIPMENT --------
        elif c == "1":
            eq_names = [name for name, eq in p.equipment_inventory.items()
                        if p.equipment.get(eq.get("slot")) != name]
            if not eq_names:
                print("  No unequipped equipment to transfer!")
                continue
            for i, name in enumerate(eq_names, 1):
                print(f"  {i}. {name}")
            idx = input("  Pick equipment: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(eq_names):
                name = eq_names[int(idx) - 1]
                party_inventory["equipment"][name] = p.equipment_inventory.pop(name)
                print(f"  ✅ {name} transferred to Party Inventory!")

        # -------- CONSUMABLE --------
        elif c == "2":
            if not p.items:
                print("  No consumables to transfer!")
                continue
            item_names = list(p.items.keys())
            for i, name in enumerate(item_names, 1):
                print(f"  {i}. {name} x{p.items[name]}")
            idx = input("  Pick item: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(item_names):
                name = item_names[int(idx) - 1]
                qty = input(f"  How many? (max {p.items[name]}): ").strip()
                if qty.isdigit() and 1 <= int(qty) <= p.items[name]:
                    qty = int(qty)
                    p.items[name] -= qty
                    if p.items[name] == 0:
                        del p.items[name]
                    party_inventory["consumables"][name] = party_inventory["consumables"].get(name, 0) + qty
                    print(f"  ✅ {qty}x {name} transferred to Party Inventory!")

        # -------- MISC ITEM --------
        elif c == "3":
            if not p.item_inventory:
                print("  No misc items to transfer!")
                continue
            misc_names = list(p.item_inventory.keys())
            for i, name in enumerate(misc_names, 1):
                print(f"  {i}. {name} x{p.item_inventory[name].get('qty', 1)}")
            idx = input("  Pick item: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(misc_names):
                name = misc_names[int(idx) - 1]
                max_qty = p.item_inventory[name].get("qty", 1)
                qty = input(f"  How many? (max {max_qty}): ").strip()
                if qty.isdigit() and 1 <= int(qty) <= max_qty:
                    qty = int(qty)
                    p.item_inventory[name]["qty"] -= qty
                    if p.item_inventory[name]["qty"] == 0:
                        del p.item_inventory[name]
                    if name in party_inventory["misc"]:
                        party_inventory["misc"][name]["qty"] += qty
                    else:
                        party_inventory["misc"][name] = {**misc_items.get(name, {}), "qty": qty}
                    print(f"  ✅ {qty}x {name} transferred to Party Inventory!")

        # -------- GOLD --------
        elif c == "4":
            if p.gold <= 0:
                print("  No Gold to transfer!")
                continue
            amt = input(f"  How much Gold? (max {p.gold}): ").strip()
            if amt.isdigit() and 1 <= int(amt) <= p.gold:
                amt = int(amt)
                p.gold -= amt
                party_inventory["gold"] += amt
                print(f"  ✅ {amt} G transferred to Party Inventory!")

        # -------- CREDIT --------
        elif c == "5":
            if p.credit <= 0:
                print("  No Credit to transfer!")
                continue
            amt = input(f"  How much Credit? (max {p.credit}): ").strip()
            if amt.isdigit() and 1 <= int(amt) <= p.credit:
                amt = int(amt)
                p.credit -= amt
                party_inventory["credit"] += amt
                print(f"  ✅ {amt} CR transferred to Party Inventory!")

        else:
            print("Invalid choice!")


def transfer_to_character(p):
    while True:
        show_party_inventory()
        print(f"\n─── Party → {p.name} ───")
        print("  1. Equipment")
        print("  2. Consumable")
        print("  3. Misc Item")
        print("  4. Gold")
        print("  5. Credit")
        print("  0. Back")

        c = input("\n> ").strip()

        if c == "0":
            return

        # -------- EQUIPMENT --------
        elif c == "1":
            if not party_inventory["equipment"]:
                print("  No equipment in Party Inventory!")
                continue
            eq_names = list(party_inventory["equipment"].keys())
            for i, name in enumerate(eq_names, 1):
                print(f"  {i}. {name}")
            idx = input("  Pick equipment: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(eq_names):
                name = eq_names[int(idx) - 1]
                p.equipment_inventory[name] = party_inventory["equipment"].pop(name)
                print(f"  ✅ {name} transferred to {p.name}!")

        # -------- CONSUMABLE --------
        elif c == "2":
            if not party_inventory["consumables"]:
                print("  No consumables in Party Inventory!")
                continue
            item_names = list(party_inventory["consumables"].keys())
            for i, name in enumerate(item_names, 1):
                print(f"  {i}. {name} x{party_inventory['consumables'][name]}")
            idx = input("  Pick item: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(item_names):
                name = item_names[int(idx) - 1]
                max_qty = party_inventory["consumables"][name]
                qty = input(f"  How many? (max {max_qty}): ").strip()
                if qty.isdigit() and 1 <= int(qty) <= max_qty:
                    qty = int(qty)
                    party_inventory["consumables"][name] -= qty
                    if party_inventory["consumables"][name] == 0:
                        del party_inventory["consumables"][name]
                    p.items[name] = p.items.get(name, 0) + qty
                    print(f"  ✅ {qty}x {name} transferred to {p.name}!")

        # -------- MISC ITEM --------
        elif c == "3":
            if not party_inventory["misc"]:
                print("  No misc items in Party Inventory!")
                continue
            misc_names = list(party_inventory["misc"].keys())
            for i, name in enumerate(misc_names, 1):
                print(f"  {i}. {name} x{party_inventory['misc'][name].get('qty', 1)}")
            idx = input("  Pick item: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(misc_names):
                name = misc_names[int(idx) - 1]
                max_qty = party_inventory["misc"][name].get("qty", 1)
                qty = input(f"  How many? (max {max_qty}): ").strip()
                if qty.isdigit() and 1 <= int(qty) <= max_qty:
                    qty = int(qty)
                    party_inventory["misc"][name]["qty"] -= qty
                    if party_inventory["misc"][name]["qty"] == 0:
                        del party_inventory["misc"][name]
                    if name in p.item_inventory:
                        p.item_inventory[name]["qty"] += qty
                    else:
                        p.item_inventory[name] = {**misc_items.get(name, {}), "qty": qty}
                    print(f"  ✅ {qty}x {name} transferred to {p.name}!")

        # -------- GOLD --------
        elif c == "4":
            if party_inventory["gold"] <= 0:
                print("  No Gold in Party Inventory!")
                continue
            amt = input(f"  How much Gold? (max {party_inventory['gold']}): ").strip()
            if amt.isdigit() and 1 <= int(amt) <= party_inventory["gold"]:
                amt = int(amt)
                party_inventory["gold"] -= amt
                p.gold += amt
                print(f"  ✅ {amt} G transferred to {p.name}!")

        # -------- CREDIT --------
        elif c == "5":
            if party_inventory["credit"] <= 0:
                print("  No Credit in Party Inventory!")
                continue
            amt = input(f"  How much Credit? (max {party_inventory['credit']}): ").strip()
            if amt.isdigit() and 1 <= int(amt) <= party_inventory["credit"]:
                amt = int(amt)
                party_inventory["credit"] -= amt
                p.credit += amt
                print(f"  ✅ {amt} CR transferred to {p.name}!")

        else:
            print("Invalid choice!")

# ----------- DEBUG -----------

def debug_menu():
    while True:
        print("\n=== DEBUG MENU ===")
        print("  1. Set Currency")
        print("  2. Set Inventory")
        print("  3. Set Stats")
        print("  0. Exit Debug")

        choice = input("\n> ").strip()

        if choice == "0":
            return
        elif choice == "1":
            debug_currency()
        elif choice == "2":
            debug_inventory()
        elif choice == "3":
            debug_stats()
        else:
            print("Invalid choice!")

       


def debug_currency():
    print("\n─── SET CURRENCY ───")
    for i, p in enumerate(players, 1):
        print(f"  {i}. {p.name} | Gold: {p.gold} G | Credit: {p.credit} CR")
    print("  0. Back")

    choice = input("\n> ").strip()
    if choice == "0" or not choice.isdigit() or int(choice) > len(players):
        return

    p = players[int(choice) - 1]
    print(f"\n  {p.name}")
    print(f"  1. Set Gold   (current: {p.gold} G)")
    print(f"  2. Set Credit (current: {p.credit} CR)")

    c = input("\n> ").strip()
    if c == "1":
        val = input("  Set Gold to: ").strip()
        if val.lstrip('-').isdigit():
            p.gold = int(val)
            print(f"  ✅ Gold set to {p.gold} G")
    elif c == "2":
        val = input("  Set Credit to: ").strip()
        if val.lstrip('-').isdigit():
            p.credit = int(val)
            print(f"  ✅ Credit set to {p.credit} CR")


def debug_inventory():
    print("\n─── SET INVENTORY ───")
    for i, p in enumerate(players, 1):
        print(f"  {i}. {p.name}")
    print("  0. Back")

    choice = input("\n> ").strip()
    if choice == "0" or not choice.isdigit() or int(choice) > len(players):
        return

    p = players[int(choice) - 1]

    while True:
        print(f"\n─── {p.name} INVENTORY (DEBUG) ───")

        # -------- CONSUMABLES --------
        print(f"\n  [Consumable Items]")
        if p.items:
            for i, (item, qty) in enumerate(p.items.items(), 1):
                print(f"  {i}. {item} x{qty}")
        else:
            print("  No items.")

        # -------- EQUIPMENT INVENTORY --------
        print(f"\n  [Equipment Inventory]")
        if p.equipment_inventory:
            for i, name in enumerate(p.equipment_inventory.keys(), 1):
                equipped = any(v == name for v in p.equipment.values())
                status = " [Equipped]" if equipped else ""
                print(f"  {i}. {name}{status}")
        else:
            print("  No equipment.")

        # -------- MISC ITEMS --------
        print(f"\n  [Misc Items]")
        if p.item_inventory:
            for i, (name, data) in enumerate(p.item_inventory.items(), 1):
                print(f"  {i}. {name} x{data.get('qty', 1)}")
        else:
            print("  No misc items.")

        print("\n  1. Add Equipment")
        print("  2. Add Consumable")
        print("  3. Add Misc Item")
        print("  4. Remove Equipment")
        print("  5. Remove Consumable")
        print("  6. Remove Misc Item")
        print("  0. Back")

        c = input("\n> ").strip()

        if c == "0":
            return

        # -------- ADD EQUIPMENT --------
        elif c == "1":
            eq_names = list(equipment_presets.keys())
            if not eq_names:
                print("  No equipment presets available!")
                continue
            for i, name in enumerate(eq_names, 1):
                item = equipment_presets[name]
                already_owned = name in p.equipment_inventory
                tag = " [Owned]" if already_owned else ""
                print(f"  {i}. [{item['slot'].upper()}] {name}{tag}")

            idx = input("  Pick equipment to add: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(eq_names):
                name = eq_names[int(idx) - 1]
                if name in p.equipment_inventory:
                    print(f"  {name} is already in {p.name}'s inventory!")
                else:
                    p.equipment_inventory[name] = equipment_presets[name]
                    print(f"  ✅ Added {name} to {p.name}'s equipment inventory!")

        # -------- ADD CONSUMABLE --------
        elif c == "2":
            item_names = list(items.keys())
            for i, name in enumerate(item_names, 1):
                print(f"  {i}. {name}")
            idx = input("  Pick item: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(item_names):
                name = item_names[int(idx) - 1]
                qty = input(f"  How many {name}? ").strip()
                if qty.isdigit():
                    p.items[name] = p.items.get(name, 0) + int(qty)
                    print(f"  ✅ Added {qty}x {name}")

        # -------- ADD MISC ITEM --------
        elif c == "3":
            misc_names = list(misc_items.keys())
            if not misc_names:
                print("  No misc items available!")
                continue
            for i, name in enumerate(misc_names, 1):
                print(f"  {i}. {name}")
            idx = input("  Pick item: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(misc_names):
                name = misc_names[int(idx) - 1]
                qty = input(f"  How many {name}? ").strip()
                if qty.isdigit():
                    if name in p.item_inventory:
                        p.item_inventory[name]["qty"] += int(qty)
                    else:
                        p.item_inventory[name] = {**misc_items[name], "qty": int(qty)}
                    print(f"  ✅ Added {qty}x {name}")

        # -------- REMOVE EQUIPMENT --------
        elif c == "4":
            eq_names = list(p.equipment_inventory.keys())
            if not eq_names:
                print("  No equipment to remove!")
                continue
            for i, name in enumerate(eq_names, 1):
                equipped = any(v == name for v in p.equipment.values())
                tag = " [Equipped]" if equipped else ""
                print(f"  {i}. {name}{tag}")

            idx = input("  Pick equipment to remove: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(eq_names):
                name = eq_names[int(idx) - 1]
                for slot, eq_name in p.equipment.items():
                    if eq_name == name:
                        unequip_item(p, slot)
                        break
                del p.equipment_inventory[name]
                print(f"  ✅ Removed {name} from {p.name}'s equipment inventory!")

        # -------- REMOVE CONSUMABLE --------
        elif c == "5":
            item_names = list(p.items.keys())
            if not item_names:
                print("  Nothing to remove!")
                continue
            for i, name in enumerate(item_names, 1):
                print(f"  {i}. {name}")
            idx = input("  Pick item to remove: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(item_names):
                name = item_names[int(idx) - 1]
                del p.items[name]
                print(f"  ✅ Removed {name}")

        # -------- REMOVE MISC ITEM --------
        elif c == "6":
            misc_names = list(p.item_inventory.keys())
            if not misc_names:
                print("  No misc items to remove!")
                continue
            for i, name in enumerate(misc_names, 1):
                print(f"  {i}. {name} x{p.item_inventory[name].get('qty', 1)}")
            idx = input("  Pick item to remove: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(misc_names):
                name = misc_names[int(idx) - 1]
                del p.item_inventory[name]
                print(f"  ✅ Removed {name}")

        else:
            print("Invalid choice!")


def debug_stats():
    print("\n─── SET STATS ───")
    for i, p in enumerate(players, 1):
        print(f"  {i}. {p.name}")
    print("  0. Back")

    choice = input("\n> ").strip()
    if choice == "0" or not choice.isdigit() or int(choice) > len(players):
        return

    p = players[int(choice) - 1]
    stat_map = {
        "1": ("hp",     "HP"),
        "2": ("sanity", "Sanity"),
        "3": ("stg",    "STG"),
        "4": ("str",    "STR"),
        "5": ("img",    "IMG"),
        "6": ("speed",  "Speed"),
        "7": ("gold",   "Gold"),
        "8": ("credit", "Credit"),
    }

    print(f"\n  {p.name}")
    for k, (attr, label) in stat_map.items():
        val = getattr(p, attr, p.stats.get(attr, 0))
        print(f"  {k}. {label}: {val}")

    c = input("\n> ").strip()
    if c in stat_map:
        attr, label = stat_map[c]
        val = input(f"  Set {label} to: ").strip()
        if val.lstrip('-').isdigit():
            if hasattr(p, attr):
                setattr(p, attr, int(val))
            else:
                p.stats[attr] = int(val)
            print(f"  ✅ {label} set to {val}")


# ---- intercept all input calls ----
_original_input = input

def game_input(prompt=""):
    LOG.flush(from_input=True)
    _drain_stdin()
    val = _original_input(prompt)
    if val.strip().lower() == "debug":
        debug_menu()
        return game_input(prompt)  # re-ask original prompt after debug
    return val

input = game_input

# ----------- MAIN MENU -----------

def main_menu():
    while True:
        print("""
██████╗  █████╗ ████████╗████████╗██╗     ███████╗
██╔══██╗██╔══██╗╚══██╔══╝╚══██╔══╝██║     ██╔════╝
██████╔╝███████║   ██║      ██║   ██║     █████╗  
██╔══██╗██╔══██║   ██║      ██║   ██║     ██╔══╝  
██████╔╝██║  ██║   ██║      ██║   ███████╗███████╗
╚═════╝ ╚═╝  ╚═╝   ╚═╝      ╚═╝   ╚══════╝╚══════╝
        """)

        print("  1. Play")
        print("  2. Party Member")
        print("  3. Party Inventory")
        print("  4. Save Game")
        print("  5. Load Game")
        print("  6. Quit")

        choice = input("\n> ").strip()

        if choice == "1":
            return
        
        elif choice == "2":
            party_screen()

        elif choice == "3": 
            party_inventory_screen()
            
        elif choice == "4":
            save_game()

        elif choice == "5":
            load_game()
            if RESUME is not None:          # a battle save was loaded: go straight back into that fight
                return

        elif choice == "6":
            print("\nGoodbye!")
            exit()

        else:
            print("Invalid choice!")


# ----------- PARTY SCREEN -----------

def party_screen():
    while True:
        print("\n=== PARTY MEMBERS ===")

        if not players:
            print("No party members yet.")
            return

        for i, p in enumerate(players, 1):
            print(f"  {i}. {p.name}")

        print("  0. Back")

        choice = input("\nSelect member: ").strip()

        if choice == "0":
            return

        if not choice.isdigit() or int(choice) < 1 or int(choice) > len(players):
            print("Invalid choice!")
            continue

        character_screen(players[int(choice) - 1])

def party_inventory_screen():
    while True:
        show_party_inventory()

        print("\n  I. Inspect item")
        print("  0. Back")

        choice = input("\n> ").strip().upper()

        if choice == "0":
            return

        elif choice == "I":
            # build full inspectable list
            all_items = []
            for name in party_inventory["equipment"]:
                all_items.append(("equipment", name))
            for name in party_inventory["consumables"]:
                all_items.append(("consumable", name))
            for name in party_inventory["misc"]:
                all_items.append(("misc", name))

            if not all_items:
                print("  Nothing to inspect!")
                continue

            for i, (kind, name) in enumerate(all_items, 1):
                tag = f"[{kind.upper()}]"
                print(f"  {i}. {tag} {name}")

            idx = input("  Pick item to inspect: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(all_items):
                kind, name = all_items[int(idx) - 1]
                if kind == "equipment":
                    # reuse existing inspect function with a dummy player
                    inspect_equipment(name, type('obj', (object,), {'equipment': {}, 'equipment_inventory': party_inventory["equipment"]})())
                elif kind == "consumable":
                    inspect_consumable(name)
                elif kind == "misc":
                    data = party_inventory["misc"][name]
                    print(f"\n─── {name} ───")
                    print(f"  Qty: {data.get('qty', 1)}")
                    if "description" in data:
                        print(f"\n  [Description]")
                        print(wrap_text(data["description"], width=60))
                    input("\n  (Press Enter to go back)")
            else:
                print("Invalid choice!")

        else:
            print("Invalid choice!")

def show_item_inventory(p):
    while True:
        print(f"\n─── {p.name} ITEM INVENTORY ───")

        if not p.item_inventory:
            print("\n  No items.")
            input("\n  (Press Enter to go back)")
            return

        items_list = list(p.item_inventory.items())
        for i, (name, data) in enumerate(items_list, 1):
            qty = data.get("qty", 1)
            print(f"  {i}. {name} x{qty}")

        print("\n  I. Inspect item")
        print("  0. Back")

        choice = input("\n> ").strip().upper()

        if choice == "0":
            return

        elif choice == "I":
            idx = input("  Pick item number to inspect: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(items_list):
                name, data = items_list[int(idx) - 1]
                print(f"\n─── {name} ───")
                print(f"  Qty: {data.get('qty', 1)}")
                if "description" in data:
                    print(f"\n  [Description]")
                    print(wrap_text(data["description"], width=60))
                input("\n  (Press Enter to go back)")
            else:
                print("Invalid choice!")

        else:
            print("Invalid choice!")


def character_screen(p):
    while True:
        w = max(30, len(p.name) + 4)             # frame grows with the name
        print(f"\n╔{'═' * w}╗")
        print(f"  {p.name}")
        print(f"╚{'═' * w}╝")
        print("  1. Stats")
        print("  2. Inventory")
        print("  3. Item Inventory")
        print("  4. Skills")
        print("  5. Transfer")          # ← ADD
        print("  0. Back")

        choice = input("\n> ").strip()

        if choice == "0":
            return
        elif choice == "1":
            show_stats(p)
        elif choice == "2":
            show_inventory(p)
        elif choice == "3":
            show_item_inventory(p)
        elif choice == "4":
            show_skills_screen(p)
        elif choice == "5":
            transfer_screen(p)         # ← ADD
        else:
            print("Invalid choice!")

def inspect_item_menu(p):
    while True:
        print(f"\n─── INSPECT ───")

        # build full list of inspectable things
        all_items = []

        # equipped items
        for slot, name in p.equipment.items():
            if name:
                all_items.append(("equipment", name))

        # equipment inventory
        for name in p.equipment_inventory:
            if name not in [v for v in p.equipment.values()]:
                all_items.append(("equipment", name))

        # consumables
        for name in p.items:
            all_items.append(("consumable", name))

        if not all_items:
            print("  Nothing to inspect!")
            input("\n  (Press Enter to go back)")
            return

        for i, (kind, name) in enumerate(all_items, 1):
            tag = "[E]" if kind == "equipment" else "[I]"
            print(f"  {i}. {tag} {name}")

        print("  0. Back")

        choice = input("\n> ").strip()

        if choice == "0":
            return

        if not choice.isdigit() or int(choice) < 1 or int(choice) > len(all_items):
            print("Invalid choice!")
            continue

        kind, name = all_items[int(choice) - 1]

        if kind == "equipment":
            inspect_equipment(name, p)
        else:
            inspect_consumable(name)


def inspect_equipment(name, p):
    # check equipment_inventory first, then equipment_presets
    item = p.equipment_inventory.get(name) or equipment_presets.get(name)

    if not item:
        print(f"  No data found for {name}!")
        input("\n  (Press Enter to go back)")
        return

    print(f"\n─── {name} ───")
    print(f"  Slot : {item.get('slot', '???').upper()}")

    # -------- DESCRIPTION --------
    if "description" in item:
        print(f"\n  [Description]")
        print(wrap_text(item['description'], width=60))

    # stat bonuses
    stat_labels = {"str": "STR", "img": "IMG", "stg": "STG", "phy": "PHY",
                   "con": "CON", "dex": "DEX", "inte": "INT", "wis": "WIS", "cha": "CHA"}
    bonuses = [(label, item[key]) for key, label in stat_labels.items() if key in item]

    if bonuses:
        print(f"\n  [Stat Bonuses]")
        for label, val in bonuses:
            print(f"  {label} +{val}")

    # passives
    if item.get("passives"):
        print(f"\n  [Passives]")
        for passive in item["passives"]:
            print(f"  - {passive.get('type', '???').replace('_', ' ')}")

     # skills unlocked
    if item_skill_list(item):
        print(f"\n  [Unlocks Skills]")
        for skill_name in item_skill_list(item):
            inspect_skill_inline(skill_name)

    # equipped status
    equipped_in = [slot for slot, eq_name in p.equipment.items() if eq_name == name]
    if equipped_in:
        print(f"\n  [Status] Equipped in {equipped_in[0].upper()} slot")
    else:
        print(f"\n  [Status] Not equipped")

    input("\n  (Press Enter to go back)")


def inspect_consumable(name):
    item = items.get(name)

    if not item:
        print(f"  No data found for {name}!")
        input("\n  (Press Enter to go back)")
        return

    print(f"\n─── {name} ───")
    print(f"  Type: Consumable")

    # -------- DESCRIPTION --------
    if "description" in item:
        print(f"\n  [Description]")
        print(wrap_text(item['description'], width=60))

    if "healHP" in item:
        print(f"  Restores {item['healHP']} HP")
    if "healSP" in item:
        print(f"  Restores {item['healSP']} SP")

    input("\n  (Press Enter to go back)")


def inspect_skill_inline(skill_name):
    key = normalize(skill_name)
    if key not in skills:
        print(f"  - {skill_name} (no data)")
        return

    skill = skills[key]
    stype = skill.get("type", "???")
    cost  = skill.get("sanity", 0)

    scale_parts = ", ".join(
        f"{v*100:.0f}% {k.upper()}" for k, v in skill.get("scale", {}).items()
    )
    scale_str = f" | Damage: {scale_parts}" if scale_parts else ""

    effect = skill.get("effect", None)
    effect_str = ""
    if isinstance(effect, dict):
        effect_str = f" | Effect: {effect.get('type','').replace('_',' ')} ({effect.get('duration',0)} turns)"
    elif isinstance(effect, list):
        effect_str = " | Effects: " + ", ".join(e.get("type","").replace("_"," ") for e in effect)

    print(f"  - {skill_name} | Type: {stype}{scale_str} | Cost: {cost} SP{effect_str}")


def show_stats(p):
    print(f"\n─── {p.name} STATS ───")

    # MAIN STATS
    print(f"\n  [Main Stats]")
    print(f"  LV       : {p.stats.get('lv', 1)}")
    print(f"  HP       : {p.hp}/{p.max_hp}")
    print(f"  STG      : {p.stg}/{p.max_stg}")
    print(f"  Sanity   : {p.sanity}/{p.max_sanity}")
    print(f"  AP       : {p.ap}/{p.max_ap}")
    print(f"  Speed    : {p.speed}")
    print(f"  STR      : {p.stats.get('str', 0)}")
    print(f"  IMG      : {p.stats.get('img', 0)}")

    # SUB STATS
    print(f"\n  [Sub Stats]")
    print(f"  PHY      : {p.stats.get('phy', 0)}")
    print(f"  CON      : {p.stats.get('con', 0)}")
    print(f"  DEX      : {p.stats.get('dex', 0)}")
    print(f"  INT      : {p.stats.get('inte', 0)}")
    print(f"  WIS      : {p.stats.get('wis', 0)}")
    print(f"  CHA      : {p.stats.get('cha', 0)}")
    print(f"  PRO      : {p.stats.get('pro', 0)}")
    print(f"  MOT      : {p.stats.get('mot', 0)}")

    # PASSIVES
    if p.passives:
        print(f"\n  [Passives]")
        if isinstance(p.passives, list):
            for passive in p.passives:
                if isinstance(passive, dict):
                    print(f"  - {passive.get('type', '???').replace('_', ' ')}")
                else:
                    print(f"  - {passive}")
        elif isinstance(p.passives, dict):
            print(f"  - {p.passives.get('type', '???').replace('_', ' ')}")

    input("\n  (Press Enter to go back)")


def show_inventory(p):
    while True:
        print(f"\n─── {p.name} INVENTORY ───")

        print(f"\n  [Currency]")
        print(f"  Gold   : {p.gold} G")
        print(f"  Credit : {p.credit} CR")

        print(f"\n  [Equipment]")
        print(f"  Weapon       : {p.equipment.get('weapon') or '---'}")
        print(f"  Armor/Shield : {p.equipment.get('armor') or '---'}")
        print(f"  Artifact     : {p.equipment.get('artifact') or '---'}")

        print(f"\n  [Consumable Items]")
        if p.items:
            for i, (item_name, qty) in enumerate(p.items.items(), 1):
                print(f"  {i}. {item_name} x{qty}")
        else:
            print("  No items.")

        print("\n  E. Manage Equipment")
        print("  I. Inspect Item")
        print("  0. Back")

        choice = input("\n> ").strip().upper()

        if choice == "0":
            return
        elif choice == "E":
            equipment_screen(p)
        elif choice == "I":
            inspect_item_menu(p)
        else:
            print("Invalid choice!")


def show_skills_screen(p):
    print(f"\n─── {p.name} SKILLS ───")

    for i, s in enumerate(p.skills, 1):
        key = normalize(s)
        if key in skills:
            skill = skills[key]
            cost = skill.get("sanity", 0)
            stype = skill.get("type", "???")
            print(f"  {i}. {s} | Type: {stype} | Cost: {cost} SP")
        else:
            print(f"  {i}. {s} (not found)")

    if getattr(p, "transform_skill", None):
        print(f"\n  [Transform Skill]")
        print(f"  - {p.transform_skill}")

    input("\n  (Press Enter to go back)")

# ----------- Use Item -----------

def use_item(user):
    if not user.items:
        type_text(f"{user.name} has no items!")
        return "fail"   # FIX: was False, so player_turn ended the turn

    print(f"\n{user.name}'s Items:")

    sorted_items = sorted(
        user.items.items(),
        key=lambda x: x[1],
        reverse=True
    )

    for i, (item_name, qty) in enumerate(sorted_items):
        print(f"{i}: {item_name} x{qty}")

    idx = safe_input(
        "Choose item (X to cancel): ",
        range(len(sorted_items)),
        allow_cancel=True
    )

    # cancel item selection
    if idx is None:
        return "fail"

    item_name, qty = sorted_items[idx]
    item = items.get(item_name)
    if item is None:   # FIX: item missing in items.json no longer crashes
        type_text(f"{item_name} is not in items.json!")
        return "fail"

    # heal HP
    if "healHP" in item:
        old_hp = user.hp
        user.heal(item["healHP"])

        healed = user.hp - old_hp

        type_text(
            f"{user.name} used {item_name} "
            f"(+{healed} HP)"
        )

    # heal sanity
    if "healSP" in item:
        old_sp = user.sanity

        user.sanity = min(
            user.max_sanity,
            user.sanity + item["healSP"]
        )

        healed = user.sanity - old_sp

        type_text(
            f"{user.name} used {item_name} "
            f"(+{healed} SP)"
        )

    # reduce quantity
    user.items[item_name] -= 1

    if user.items[item_name] <= 0:
        del user.items[item_name]

    return True


# ----------- SAVE / LOAD -----------
import pickle

SAVE_DIR   = os.path.join(BASE_DIR, "saves")
SAVE_SLOTS = 3         # slots every game starts with (more can be added in the save menu)
MAX_SLOTS  = 30
SLOT_META  = os.path.join(SAVE_DIR, "slots.json")     # {"count": 5, "names": {"2": "Before the boss"}}
RESUME     = None      # set by load_game() when the loaded save was made in the middle of a battle


class _SaveUnpickler(pickle.Unpickler):
    """Maps the saved classes onto this module, whatever it was called when the save was made."""
    def find_class(self, module, name):
        if module in ("__main__", "HoEBA_v9", __name__) and name in globals():
            return globals()[name]
        return super().find_class(module, name)


def _save_path(slot):
    return os.path.join(SAVE_DIR, f"slot{slot}.sav")


def _read_save(slot):
    """None = empty slot, {"corrupt": True} = unreadable file, else the saved dict."""
    path = _save_path(slot)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "rb") as f:
            data = _SaveUnpickler(f).load()
        if not isinstance(data, dict) or "state" not in data or "meta" not in data:
            return {"corrupt": True}
        return data
    except Exception:
        return {"corrupt": True}


def _slot_meta():
    """Slot count + custom names, kept in saves/slots.json (missing / broken file = defaults)."""
    count, names = SAVE_SLOTS, {}
    try:
        with open(SLOT_META, encoding="utf-8") as f:
            m = json.load(f)
        count = int(m.get("count", SAVE_SLOTS))
        names = {str(k): str(v) for k, v in dict(m.get("names", {})).items()}
    except Exception:
        pass
    return {"count": max(SAVE_SLOTS, min(MAX_SLOTS, count)), "names": names}


def _write_slot_meta(m):
    try:
        os.makedirs(SAVE_DIR, exist_ok=True)
        with open(SLOT_META, "w", encoding="utf-8") as f:
            json.dump(m, f, ensure_ascii=False, indent=1)
        return True
    except Exception as ex:
        menu_text(f"  Could not write {SLOT_META}: {ex}")
        return False


def _slot_count():
    return _slot_meta()["count"]


def _slot_name(slot):
    return _slot_meta()["names"].get(str(slot)) or f"Slot {slot}"


def _add_slot():
    """One more empty slot. Returns the new slot number, or None at the limit."""
    m = _slot_meta()
    if m["count"] >= MAX_SLOTS:
        return None
    m["count"] += 1
    return m["count"] if _write_slot_meta(m) else None


def _rename_slot_dialog():
    """Pick a slot, type a new name ('-' or empty = back to 'Slot N')."""
    m = _slot_meta()
    opts = [(str(s), f"{_slot_name(s)}: {_slot_label(_read_save(s))}") for s in range(1, m["count"] + 1)]
    opts.append(("0", "Back"))
    pick = choose_option("Rename which slot?", opts)
    if pick == "0":
        return
    new = input(f"New name for slot {pick} (max 24 letters, - = reset): ").strip()
    if new.lower() in ("x", "back"):
        return
    m = _slot_meta()
    if new in ("", "-"):
        m["names"].pop(pick, None)
    else:
        m["names"][pick] = new[:24]
    _write_slot_meta(m)


def _any_saves():
    return any(os.path.exists(_save_path(s)) for s in range(1, _slot_count() + 1))


def _slot_label(data):
    if data is None:
        return "Empty"
    if data.get("corrupt"):
        return "Unreadable file"
    m = data["meta"]
    where = f"Round {m['round']}" if m.get("kind") == "battle" else "Party (before battle)"
    return f"{m.get('time', '?')} | {where} | {', '.join(m.get('party', []))}"


def save_game(current=None):
    """current = the player whose action menu is open (battle save); None = party save (main menu).
    Returns True when something was saved."""
    import datetime
    while True:                                     # slot list: pick one, add a slot, or rename a slot
        count = _slot_count()
        opts = [(str(s), f"{_slot_name(s)}: {_slot_label(_read_save(s))}") for s in range(1, count + 1)]
        if count < MAX_SLOTS:
            opts.append(("+", "Add new slot"))
        opts.append(("R", "Rename a slot"))
        opts.append(("0", "Cancel"))
        pick = choose_option("Save game: pick a slot", opts)
        if pick == "0":
            return False
        if pick == "+":
            _add_slot()
            continue
        if pick.upper() == "R":
            _rename_slot_dialog()
            continue
        break
    slot = int(pick)
    if _read_save(slot) is not None:
        if choose_option(f"{_slot_name(slot)} is used. Overwrite?", [("1", "Yes, overwrite"), ("0", "No, cancel")]) != "1":
            return False

    state = {"players": players, "backup_party": backup_party, "party_inventory": party_inventory}
    in_battle = current is not None
    if in_battle:
        state.update(
            enemies=enemies, all_characters=all_characters, turn_order=turn_order,
            battle_round=battle_round, counted_dead_players=counted_dead_players,
            enemy_kill_count=enemy_kill_count, campaign=campaign, current=current,
        )
    meta = {
        "time": datetime.datetime.now().strftime("%d-%b %H:%M"),
        "kind": "battle" if in_battle else "party",
        "round": battle_round if in_battle else 0,
        "party": [p.name for p in list(players) + list(backup_party)],
    }
    try:
        os.makedirs(SAVE_DIR, exist_ok=True)
        tmp = _save_path(slot) + ".tmp"
        with open(tmp, "wb") as f:
            pickle.dump({"meta": meta, "state": state}, f)
        os.replace(tmp, _save_path(slot))          # the old save is only replaced once the new one is complete
    except Exception as ex:
        type_text(f"Save FAILED: {ex}")
        return False
    type_text(f"Game saved to {_slot_name(slot)}.")
    return True


def load_game():
    """Returns True when a save was loaded. A battle save also sets RESUME (the fight continues from the
    saved player's action menu)."""
    global RESUME
    opts = []
    for s in range(1, _slot_count() + 1):
        data = _read_save(s)
        if data is not None:
            opts.append((str(s), f"{_slot_name(s)}: {_slot_label(data)}"))
    if not opts:
        print("\nNo saved games found.")
        return False
    opts.append(("0", "Cancel"))
    pick = choose_option("Load game: pick a slot", opts)
    if pick == "0":
        return False
    data = _read_save(int(pick))
    if data is None or data.get("corrupt"):
        print("\nThat save is unreadable.")
        return False
    st = data["state"]
    g_ = globals()
    g_["players"] = st["players"]
    g_["backup_party"] = st["backup_party"]
    g_["party_inventory"] = st["party_inventory"]
    RESUME = st if data["meta"].get("kind") == "battle" else None
    print(f"\nLoaded {_slot_name(int(pick))}.")
    return True


# ----------- START -----------

players = None
backup_party = []

if _any_saves():
    if choose_option("Saved game found", [("1", "New game"), ("2", "Load a saved game")]) == "2":
        load_game()                 # sets players / backup_party / party_inventory (and RESUME for a battle save)

if players is None:
    players = choose_team(player_presets, "player")
    backup_party = []

while RESUME is None:
    main_menu()
    if RESUME is not None:          # a battle save was loaded from the main menu
        break

    campaign = choose_campaign()
    if campaign is None:
        continue   # back to main menu
    break

if RESUME is not None:
    campaign = RESUME["campaign"]

for p in (players if RESUME is None else []):      # a loaded battle already has its Slow Start applied
    for passive in p.passives:
        if isinstance(passive, dict):
            if passive.get("type", "").replace(" ", "_") == "Slow_Start:_Dagger_Stance":
                p.slow_start_active = True
                p.damage_mult *= 0.75
                add_damage_reduction(p, 0.75, 9999)
                type_text(f"{p.name} Slow Start: Dagger Stance — -25% DMG dealt and received")

for p in list(players) + list(backup_party):        # make sure equipped items' skills are on the skill list
    sync_equipment_skills(p)

enemies = RESUME["enemies"] if RESUME is not None else [e for e in (spawn_enemy(name) for name, _ in campaign["enemies"]) if e]   # FIX: skip unknown enemies


if RESUME is not None:
    all_characters = RESUME["all_characters"]
else:
    all_characters = players + enemies
    all_characters.sort(key=lambda x: x.speed, reverse=True)

    print("\nTurn Order:")
    for c in all_characters:
        update_status(c)
        print(f"{c.name} (SPD: {c.get_speed()})")




# ----------- GAME LOOP -----------

if RESUME is not None:                      # continue a saved fight
    battle_round = RESUME["battle_round"]
    counted_dead_players = RESUME["counted_dead_players"]
    turn_order = RESUME["turn_order"]
    enemy_kill_count = RESUME["enemy_kill_count"]
    resume_char = RESUME["current"]
    RESUME = None
    print(f"\n[Save loaded] Round {battle_round}: back to {resume_char.name}'s turn.")
else:
    battle_round = 0
    counted_dead_players = set()   # FIX: remember who was already counted as dead
    resume_char = None
LOG.active = True   # typewriter + Enter pacing ON from here

while True:
    _resuming_round = resume_char is not None
    if _resuming_round:                     # loaded mid-round: setup was already done before the save
        print(f"\n{'='*30}")
        print(f"  TURN {battle_round}")
        print(f"{'='*30}")
    else:
        LOG.flush(boundary=True)   # show anything still queued from the last round
        battle_round += 1
        print(f"\n{'='*30}")
        print(f"  TURN {battle_round}")
        print(f"{'='*30}")

    # =========== BACKUP PARTY TICK ===========
        for c in backup_party:
            if c.in_backup:
                hp_regen  = int(c.max_hp * 0.10)
                sp_regen  = int(c.max_sanity * 0.20)
                c.hp      = min(c.hp + hp_regen, c.max_hp)
                c.sanity  = min(c.sanity + sp_regen, c.max_sanity)
                type_text(f"{c.name} (Backup): +{hp_regen} HP, +{sp_regen} SP ({c.hp}/{c.max_hp} HP | {c.sanity}/{c.max_sanity} SP)")

        # -------- AT LEAST 1 MEMBER MUST BE IN BATTLE --------
        if not any(p.is_alive() and p.in_battle for p in players):
            alive_backups = [b for b in backup_party if b.is_alive()]
            if alive_backups:
                redeploy_character(max(alive_backups, key=lambda b: b.hp), forced=True)

        # =========== PHASE 1 ==============

        # -------- PLAYERS KILLED TRACKING --------
        dead_players = [p for p in players if not p.is_alive()]
        for dead in dead_players:
            if dead in counted_dead_players:   # FIX: count each death only once
                continue
            counted_dead_players.add(dead)
            for e in enemies:
                if e.is_alive():
                    e.players_killed += 1

        all_characters = [c for c in all_characters if c.is_alive()]
        enemy_kill_count = 0

        # FIX: units in backup can still redeploy, so they count as "still alive"
        if not any(p.is_alive() for p in players) and not any(b.is_alive() for b in backup_party):
            print("\nEnemy Wins!")
            break

        if not any(e.is_alive() for e in enemies):
            print("\nPlayer Wins!")
            break

   
        # =========== PHASE 2 ==============
        for c in all_characters:
            update_status(c)

        # =========== PHASE 3 ==============
        turn_order = sorted(all_characters, key=lambda x: x.get_speed(), reverse=True)

    
    # -------- TURN LOOP --------
    # =========== PHASE 4 ==============
    for character in turn_order:

        # FIX: dead units do nothing (no stun text, no Assist Shot prompt)
        if not character.is_alive():
            continue

        # swapped out earlier this round -> no backup prompt until next round
        if character.in_backup and getattr(character, "just_swapped_round", -1) == battle_round:
            continue

        # -------- LOADED SAVE: skip everyone before the saved player, then reopen their action menu --------
        if resume_char is not None:
            if character is not resume_char:
                continue
            resume_char = None
            targets = get_targets(enemies)
            allies = get_targets(players)
            result = player_turn(character, targets, allies, resumed=True)
            LOG.end_action()
            if result == "escape":
                print("Game End")
                exit()
            continue

        if character.assist_pending:
            assist_targets = get_targets(enemies)   # FIX: only living enemies
            if assist_targets:
                trigger_bullet_assist(character, assist_targets)
            character.assist_pending = False

       
        # Indestructible: the Shield turns into HP at the start of the unit's next turn, even if that turn is skipped
        update_shield_to_heal(character)

       # ===== STUN SYSTEM (update_stun_and_stagger is revived and used here) =====
        if update_stun_and_stagger(character):
            continue

        update_banish_state(character, players, enemies)

        # FIX: backup units are not "in battle", but they still get their Redeploy prompt below
        if not character.is_alive() or (not character.in_battle and not character.in_backup):
            continue

        dead_enemies = [e for e in enemies if not e.is_alive()]
        enemy_kill_count += len(dead_enemies)

        # -------- CORPSE CONSUMING TRIGGER --------
        for dead in dead_enemies:
            # check if dead enemy is a Corrupted Corpse
            if dead.name == "Corrupted Corpse":
                # notify all Twisted Remains in the enemy team
                for e in enemies:
                    if e.is_alive() and "Corpse Consuming" in e.skills:
                        e.corpse_consuming_ready = True
                        type_text(f"{dead.name} has fallen... {e.name} senses the corpse!")

        enemies = [e for e in enemies if e.is_alive()]

        update_ranger_protection(enemies, enemy_kill_count)
        update_damage_reduction(character)
        update_damage_buff(character) 
        update_stat_mult(character)     
        update_temp_stats(character)
        update_stg_boost(character)
        

        if character.team == "player":
            regen_sanity(character, 5) 
        character.regen_ap()

        if character.team == "player":
            targets = get_targets(enemies)
            allies = get_targets(players)
        else:
            targets = get_targets(players)
            allies = get_targets(enemies)

        if not targets:
            continue

        # PLAYER
        # PLAYER
        if character.team == "player":
            # -------- BACKUP REDEPLOY PROMPT --------
            if character.in_backup:
                character.backup_turns = getattr(character, "backup_turns", 0) + 1
                nobody_fighting = not any(p.is_alive() and p.in_battle for p in players)

                if character.backup_turns >= MAX_BACKUP_TURNS or nobody_fighting:
                    redeploy_character(character, forced=True)      # retreat limit reached / field is empty
                else:
                    left = MAX_BACKUP_TURNS - character.backup_turns
                    field = [p for p in players if p.is_alive() and p.in_battle]
                    print(f"\n{character.name} (Backup) | HP: {character.hp}/{character.max_hp} | SP: {character.sanity}/{character.max_sanity}")
                    print(f"It's {character.name}'s turn. Forced back into battle in {left} turn(s).")
                    opts = [("1", "Join the battle")]
                    for n, m in enumerate(field, 2):
                        opts.append((str(n), f"Swap places with {m.name} | HP: {m.hp}/{m.max_hp} | STG: {m.stg}/{m.max_stg}"))
                    opts.append(("0", "Stay in backup"))
                    pick = choose_option(f"{character.name}: redeploy?", opts)

                    if pick == "1":
                        redeploy_character(character)
                    elif pick == "0":
                        type_text(f"{character.name} stays in backup.")
                    else:
                        swap_places(character, field[int(pick) - 2])
                continue   # ← skip normal turn either way

            result = player_turn(character, targets, allies)
            LOG.end_action()
            if result == "escape":
                print("Game End")
                exit()
        else:
            character.turn_counter += 1
            enemy_turn_banner(character.name)

                    # set overturn actions based on passive
            has_overturn_1 = any(ptype(p) == "Overturn_I"  for p in (character.passives if isinstance(character.passives, list) else []))
            has_overturn_2 = any(ptype(p) == "Overturn_II" for p in (character.passives if isinstance(character.passives, list) else []))

            if has_overturn_1:
                character.overturn_actions = 1
            elif has_overturn_2:
                character.overturn_actions = 2
            else:
                character.overturn_actions = 0

            enemy_ai_turn(character, targets, allies)
            LOG.end_action()

    # =========== PHASE 5: COUNTER ===========
    for c in all_characters:
        if c.pending_counter_attacker:
            c.resolve_counter()
            c.pending_counter_attacker = None
    
    # =========== PHASE 6 ===========
    for c in all_characters:
        c.assist_used = False
        c.shield_hit_this_turn = False

        # 🔥 Immortal Shield duration
        if getattr(c, "immortal_shield", False):
            c.immortal_duration -= 1

            if c.immortal_duration <= 0:
                c.assist_used = False
                c.immortal_shield = False
                type_text(f"{c.name}'s Torii Shield expired!")