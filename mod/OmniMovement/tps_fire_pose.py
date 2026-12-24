"""The Pre-Sequel's firing pose while sprinting on the ground.

Reuses BL2's weak ownership and conditional rollback, not its character profiles.
Do not change falling, offhand shield, ADS, skill, or aim state.
Athena shield-active main-hand posture may use a bounded native weight blend.
Use the existing native StartFire retry while the new graph evaluates.
"""
import unrealsdk

from . import fields
from .fire_pose import AdaptiveFirePose, _BoundFirePose, FirePose, _same_live_instance


def _address(obj):
    return FirePose._alias_address(obj)


def _labels(node):
    return [str(child.Name) for child in node.Children]


def _named(node, cls, name):
    return node is not None and str(node.Class.Name) == cls and str(node.NodeName) == name


def _select_exact(pawn):
    """Prove a single exact TPS hip-fire path; never select the shield posture."""
    try:
        tree = pawn.Arms.Animations
        nodes = tuple(tree.AnimTickArray)
        live = {_address(n) for n in nodes}
        prefix = pawn._path_name() + '.'
        def owned(n):
            return n is not None and _address(n) is not None and _address(n) in live and n._path_name().startswith(prefix)
        def child(n, index):
            c = n.Children[index].Anim
            if not owned(c):
                raise ValueError('unowned node')
            return c
        matches = []
        for aim in nodes:
            if not (owned(aim) and _named(aim, 'WillowAnimNode_AimState', 'AimState') and _labels(aim) == ['Idle','IronSights','Transition 1','Transition 2']):
                continue
            falling = child(aim, 0)
            if not (_named(falling, 'WillowAnimNode_Falling', 'Falling') and _labels(falling) == ['Pass Thru','Start','Idle','End']):
                continue
            node = child(falling, 0)
            if not (_named(node, 'AnimNodeBlendByPosture', 'Posture') and _labels(node) == ['Standing','Crouched','Sprinting']):
                continue
            if int(node.ActiveChildIndex) != 2 or float(node.NodeTotalWeight) <= 0.5:
                continue
            normal, crouch, sprint = (child(node, i) for i in range(3))
            if not (_named(normal,'AnimNodeBlendBySpeed','MoveAnim') and _labels(normal) == ['Standing','Running'] and _same_live_instance(normal,crouch)):
                continue
            if not (_named(sprint,'WillowAnimNode_Condition','DualWieldSwitch') and _labels(sprint) == ['FALSE','TRUE']):
                continue
            for idx, expected in enumerate((('Sprint_LowGravity','Sprint'),('Sprint_DualWield_LowGravity','Sprint_DualWield'))):
                gravity = child(sprint,idx)
                if not (_named(gravity,'OzWillowAnimNode_OptimizeCondition','Optimize Condition') and _labels(gravity) == ['FALSE','TRUE']):
                    break
                leaves = [child(gravity,i) for i in range(2)]
                if any(str(n.Class.Name) != 'WillowAnimNodeSequence' for n in leaves) or tuple(str(n.AnimSeqName) for n in leaves) != expected:
                    break
            else:
                matches.append((node, normal, sprint))
        return matches[0] if len(matches) == 1 else None
    except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
        return None


def _compatible_profiles(pawn, *, dual=False):
    """Accept alternate stock single-hand sprint wrappers, never arbitrary nodes.

    Require unique local Falling pass-through, the known posture/MoveAnim
    contract and exclusively named sprint leaves. No shield, dual-hand-only,
    unknown condition or skill branch can qualify. Native skill trees are
    excluded by the caller.
    """
    try:
        nodes = tuple(pawn.Arms.Animations.AnimTickArray)
        live = {_address(n) for n in nodes}
        prefix = pawn._path_name() + '.'
        def owned(n):
            return (n is not None and _address(n) is not None and
                    _address(n) in live and n._path_name().startswith(prefix))
        def children(n):
            if not owned(n):
                raise ValueError('foreign animation node')
            result = tuple(c.Anim for c in n.Children)
            if not all(owned(c) for c in result):
                raise ValueError('foreign child')
            return result
        def sprint_leaves(n, depth=0):
            if not owned(n) or depth > 3:
                return None
            if str(n.Class.Name) == 'WillowAnimNodeSequence':
                name = str(n.AnimSeqName)
                return (name,) if name in ('Sprint','Sprint_LowGravity','Sprint_DualWield','Sprint_DualWield_LowGravity') else None
            if _named(n,'AnimNodeBlend','DualWieldSwitch'):
                if _labels(n) != ['Child1','Child2']:
                    return None
            elif (_named(n,'OzWillowAnimNode_OptimizeCondition','Optimize Condition') or
                  _named(n,'WillowAnimNode_Condition','DualWieldSwitch')):
                if _labels(n) != ['FALSE','TRUE']:
                    return None
            else:
                return None
            parts = [sprint_leaves(c,depth+1) for c in children(n)]
            return tuple(v for part in parts for v in part) if all(parts) else None
        matches = []
        for falling in nodes:
            try:
                if not (owned(falling) and _named(falling,'WillowAnimNode_Falling','Falling') and
                        _labels(falling) == ['Pass Thru','Start','Idle','End']):
                    continue
                # Only the pass-through must be present; other falling slots
                # may legitimately be null in a character's authored graph.
                node = falling.Children[0].Anim
                if not (owned(node) and _named(node,'AnimNodeBlendByPosture','Posture') and
                        _labels(node) == ['Standing','Crouched','Sprinting']):
                    continue
                normal, crouch, sprint = children(node)
                # Athena's tree wraps MoveAnim in a local AimOffset. Keep that offset in the firing path, not its child.
                move = normal
                if (_named(normal,'AnimNodeAimOffset','Aim_Single') or
                        _named(normal,'AnimNodeAimOffset','Aim_Offhand')):
                    if _labels(normal) != ['Input']:
                        continue
                    move = children(normal)[0]
                if not (_named(move,'AnimNodeBlendBySpeed','MoveAnim') and
                        _labels(move) == ['Standing','Running'] and
                        _same_live_instance(normal,crouch)):
                    continue
                if int(node.ActiveChildIndex) != 2 or float(node.NodeTotalWeight) <= 0.5:
                    continue  # Prototype's dormant mode trees are not candidates
                if _address(normal) == _address(sprint) or _address(crouch) == _address(sprint):
                    continue
                leaves = sprint_leaves(sprint)
                if not leaves or ('Sprint' not in leaves and not (dual and all(v.startswith('Sprint_DualWield') for v in leaves))):
                    continue
                matches.append(((node,normal,sprint), leaves))
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
                continue
        return tuple(matches)
    except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
        return ()


def _select_compatible(pawn):
    profiles = _compatible_profiles(pawn)
    return profiles[0][0] if len(profiles) == 1 else None


def _select_dual(pawn):
    """Require a verified shared dual switch or independent paired posture paths.

    Like BL2 Salvador, every accepted branch has its own local sprint and
    normal targets. Do not edit unknown extra arms or shield-only nodes.
    """
    profiles = _compatible_profiles(pawn, dual=True)
    if len(profiles) == 1:
        profile, leaves = profiles[0]
        if 'Sprint' in leaves and 'Sprint_DualWield' in leaves:
            return (profile,)
    if len(profiles) == 2:
        (a, la), (b, lb) = profiles
        if ('Sprint' in lb and all(v.startswith('Sprint_DualWield') for v in la)):
            a, b, la, lb = b, a, lb, la
        if ('Sprint' in la and all(v.startswith('Sprint_DualWield') for v in lb)
                and len({_address(x) for x in (*a, *b)}) == 6):
            return (a,b)
    return ()


def _select(pawn):
    return _select_exact(pawn) or _select_compatible(pawn)


class _GroundPose(_BoundFirePose):
    def __init__(self, node, normal, sprint):
        super().__init__(node)
        self._normal = unrealsdk.unreal.WeakPointer(normal)
        self._sprint = unrealsdk.unreal.WeakPointer(sprint)
        self._normal_address = _address(normal)
        self._sprint_address = _address(sprint)
        self._alias_root = unrealsdk.unreal.WeakPointer(node)
        self._ready_checks = 0
        self._first_wait = None

    def apply(self, pawn, weapon):
        node = self._resolve(pawn, weapon)
        if node is None:
            return False
        if self._alias_blocked_node_address == _address(node):
            return False
        try:
            normal, sprint = self._normal(), self._sprint()
            if (_address(normal) != self._normal_address or _address(sprint) != self._sprint_address or
                    _address(node.Children[0].Anim) != self._normal_address):
                self._release_aliases(node)
                return False
            current = _address(node.Children[2].Anim)
            if self.aliases_active:
                if current == self._normal_address:
                    return True
                self._release_aliases(node)
                return False
            if self._alias_links:
                self._release_aliases(node)
                if self._alias_links or self._alias_blocked_node_address == _address(node):
                    return False
            if current != self._sprint_address:
                return False
            self._set_alias_link(node, 2, sprint, normal)
            self.aliases_active = True
            self._ready_checks = 0
            self._first_wait = None
            return True
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            self._release_aliases(node)
            return False

    def ready_for_shot(self, pawn, weapon, now, released):
        """One bounded native retry window per alias lifetime, never replay input.

        The original sprint branch may retain stale weight after being detached.
        Require positive evidence that the replacement branch was evaluated, not
        a zero weight on a node no longer traversed by the animation graph.
        """
        try:
            node = self._resolve(pawn, weapon)
            normal = self._normal()
            if (not self.aliases_active or node is None or normal is None or
                    _address(normal) != self._normal_address or
                    _address(node.Children[2].Anim) != self._normal_address):
                return True
            # NodeTotalWeight is accumulated by the native animation update.
            root_weight = float(node.NodeTotalWeight)
            normal_weight = float(normal.NodeTotalWeight)
            if root_weight > 0.5 and normal_weight >= 0.9 * root_weight:
                return True
            # Native StopFire records a released trigger while bFireDelay is set.
            # Do not defer again in that case: native PostFireDelay must be able
            # to finish the original tap and stop it without us injecting fire.
            if released:
                return True
            if self._first_wait is None:
                self._first_wait = now
            if (self._ready_checks >= 2 or now < self._first_wait or
                    now - self._first_wait >= 0.05):
                return True
            self._ready_checks += 1
            return False
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            return True


class _ShieldPose(_GroundPose):
    """Blend only the verified main-hand posture while Aspis is deployed.

    Keep the native sprint child connected during the raising blend. If the
    native posture evaluator refuses the weights, fall back to the alias rather
    than indefinitely delaying shots. Never write actual child weights.
    """
    ENTER = 0.055
    EXIT = 0.24
    MAX_WAIT = 0.085
    MAX_CHECKS = 16

    def __init__(self, node, normal, sprint):
        super().__init__(node, normal, sprint)
        self._phase = 'idle'
        self._blend_started = None
        self._blend_checks = 0

    def restore(self):
        super().restore()
        self._phase = 'idle'
        self._blend_started = None
        self._blend_checks = 0

    def _weight_target(self, node, index, duration):
        target = [float(i == index) for i in range(3)]
        # Only the known standing/crouched/sprinting graph is eligible.
        if len(node.TargetWeight) != 3 or int(node.ActiveChildIndex) != 2:
            return False
        self.target = index
        node.TargetWeight = target
        node.BlendTimeToGo = duration
        return list(node.TargetWeight) == target

    def _owned_graph(self, node):
        return (node is not None and int(node.ActiveChildIndex) == 2
                and _address(node.Children[0].Anim) == self._normal_address
                and _address(node.Children[1].Anim) == self._normal_address
                and _address(node.Children[2].Anim) == (self._normal_address if self.aliases_active else self._sprint_address))

    def _normal_ready(self, node):
        normal = self._normal()
        root = float(node.NodeTotalWeight)
        return (normal is not None and root > 0.5
                and float(node.Children[0].Weight) >= 0.90
                and float(normal.NodeTotalWeight) >= 0.90 * root)

    def _fallback(self, pawn, weapon):
        self._phase = 'alias'
        # Use the plain alias on unsupported or native-overwritten
        # weights; conditional restoration remains with FirePose.restore.
        return super().apply(pawn, weapon)

    def raise_pose(self, pawn, weapon, now):
        try:
            node = self._resolve(pawn, weapon)
            if not self._owned_graph(node):
                return self._fallback(pawn, weapon)
            if self._phase == 'alias':
                return super().apply(pawn, weapon)
            if self._phase not in ('raising', 'raised'):
                # Do not take over unrelated target weights.
                if list(node.TargetWeight) != [0.,0.,1.]:
                    # A retap while finishing the identical-alias handoff can
                    # use the already selected normal target without snapping.
                    if self._phase == 'lower-prep' and list(node.TargetWeight) == [1.,0.,0.]:
                        self._phase = 'raising'
                        self._blend_started = now
                        self._blend_checks = 0
                        return True
                    return self._fallback(pawn, weapon)
                if not self._weight_target(node, 0, self.ENTER):
                    return self._fallback(pawn, weapon)
                self._phase = 'raising'
                self._blend_started = now
                self._blend_checks = 0
            elif list(node.TargetWeight) != [1.,0.,0.]:
                # Native or another writer reclaimed the target. No repeated
                # writes to fight it; return to the already validated alias.
                self.target = None
                return self._fallback(pawn, weapon)
            if self._normal_ready(node):
                self._phase = 'raised'
            return True
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            return self._fallback(pawn, weapon)

    def ready_for_shot(self, pawn, weapon, now, released):
        if self._phase == 'alias':
            return super().ready_for_shot(pawn, weapon, now, released)
        try:
            node = self._resolve(pawn, weapon)
            if (self._phase in ('raising', 'raised') and self._owned_graph(node)
                    and list(node.TargetWeight) == [1.,0.,0.]
                    and self._normal_ready(node)):
                # Switch the remaining nearly-zero sprint branch to the same
                # normal pose. This keeps the shot direction right.
                self._fallback(pawn, weapon)
                return super().ready_for_shot(pawn, weapon, now, released)
            if (self._phase in ('raising', 'raised') and not released
                    and self._owned_graph(node) and list(node.TargetWeight) == [1.,0.,0.]
                    and self._blend_started is not None
                    and 0 <= now - self._blend_started < self.MAX_WAIT
                    and self._blend_checks < self.MAX_CHECKS):
                self._blend_checks += 1
                return False
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            pass
        self._fallback(pawn, weapon)
        return super().ready_for_shot(pawn, weapon, now, released)

    def lower_pose(self, pawn, weapon, now):
        """Return True only while native lowering is still in progress."""
        try:
            node = self._resolve(pawn, weapon)
            if not self._owned_graph(node):
                return False
            if self._phase == 'lowering':
                return (list(node.TargetWeight) == [0.,0.,1.]
                        and self._blend_started is not None
                        and 0 <= now - self._blend_started < self.EXIT + 0.05
                        and float(node.Children[2].Weight) < 0.99)
            # If the alias fallback kept the sprint child weighted, first
            # transfer weight to the identical normal branch. Restoring the
            # original link at full sprint weight would snap the weapon up.
            if self.aliases_active and list(node.TargetWeight) == [0.,0.,1.]:
                if not self._weight_target(node, 0, self.ENTER):
                    return False
                self._phase = 'lower-prep'
                self._blend_started = now
                return True
            if self.target != 0 or list(node.TargetWeight) != [1.,0.,0.]:
                return False
            if not self._normal_ready(node):
                if self._phase != 'lower-prep':
                    self._phase = 'lower-prep'
                    self._blend_started = now
                return self._blend_started is not None and 0 <= now-self._blend_started < self.MAX_WAIT + .05
            self._release_aliases(node)
            if self._alias_links or _address(node.Children[2].Anim) != self._sprint_address:
                return False
            if not self._weight_target(node, 2, self.EXIT):
                return False
            self._phase = 'lowering'
            self._blend_started = now
            return True
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            return False


class _AthenaTapPose(_ShieldPose):
    ENTER = 0.035
    EXIT = 0.24
    MAX_WAIT = 0.065


class TPSGroundFirePose(AdaptiveFirePose):
    """Only the known hip-fire topology; native skill trees remain native."""
    def __init__(self):
        super().__init__()
        self._last_shot = None
        self._shield_mode = False
        self._native_exit_seen = set()
        self._native_key = None

    def restore(self):
        super().restore()
        self._last_shot = None
        self._shield_mode = False
        self._native_exit_seen.clear()
        self._native_key = None

    @staticmethod
    def _owner_key(pawn):
        return (_address(pawn), _address(fields.get_weapon(pawn)), _address(pawn.Arms.Animations),
                _address(fields.get_offhand(pawn)))

    def _native_lower(self, pawn, firing):
        key = self._owner_key(pawn)
        if self._native_key != key or firing:
            self._native_exit_seen.clear()
            self._native_key = key
        if firing:
            return
        nodes = tuple(fields.sprint_fire_nodes(pawn))
        if all(_address(n) in self._native_exit_seen for n in nodes):
            return
        live = {_address(n) for n in pawn.Arms.Animations.AnimTickArray}
        for node in nodes:
            address = _address(node)
            if (address is None or address in self._native_exit_seen or address not in live
                    or not node._path_name().startswith(pawn._path_name() + '.')
                    or str(node.NodeName) != 'FireWhileSprintingSwitch'
                    or str(node.Class.Name) not in ('AnimNodeBlend', 'WillowAnimNode_Condition', 'OzWillowAnimNode_OptimizeCondition')
                    or len(node.Children) != 2):
                continue
            # Retune an already-native return to the sprint child once.
            # Never initiate a blend or change the target/current weights.
            if float(node.Child2WeightTarget) <= .001 and float(node.Child2Weight) > .01 and float(node.BlendTimeToGo) > 0.0:
                node.BlendTimeToGo = .24
                self._native_exit_seen.add(address)

    def prepare_offhand(self, pc):
        # Mode 1 does not use the primary native blend gate. Alias only
        # already validated live branches; never synthesize an offhand shot.
        try:
            pawn = fields.get_pawn(pc)
            if (fields.get_offhand(pawn) is None or len(self._branches) != 2
                    or self._keys != self._owner_key(pawn)):
                return
            if not all([b._fallback(pawn, fields.get_weapon(pawn)) for b in self._branches]):
                self._clear_branches()
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            self._clear_branches()

    def ready_for_shot(self, pc):
        try:
            pawn = fields.get_pawn(pc)
            weapon = fields.get_weapon(pawn)
            if (not self._branches or int(fields.get_physics(pawn)) != 1 or bool(fields.sprint_fire_nodes(pawn))
                    or self._keys != self._owner_key(pawn)):
                return True
            # Evaluate every owned branch (no short-circuit starvation).
            return all([branch.ready_for_shot(pawn, weapon, float(fields.world_time(fields.get_world(pc))),
                                             bool(pc.bFireDelayStopped)) for branch in self._branches])
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            return True

    def idle(self, pawn):
        """Nothing applied, nothing left to undo and no native nodes to lower."""
        return not (self._branches or self._retired_aliases or self._last_shot is not None
                    or fields.sprint_fire_nodes(pawn))

    LOWERED_AFTER = 1.5  # Seconds; the game's own blends are much shorter

    def resting(self, pawn, since_shot):
        """Nothing to do before the next shot. Native nodes are lowered only from a raised pose.

        A node in an unused part of the tree can stay raised, so that is not waited for forever."""
        if self._branches or self._retired_aliases or self._last_shot is not None:
            return False
        return since_shot > self.LOWERED_AFTER or not any(
            float(node.Child2Weight) > .01 for node in fields.sprint_fire_nodes(pawn))

    def update(self, pc, *, eligible, firing, now):
        self._drain_retired_aliases()
        try:
            pawn = fields.get_pawn(pc)
            weapon = fields.get_weapon(pawn)
            if (not eligible or weapon is None or int(fields.get_physics(pawn)) != 1):
                self.restore()
                return
            if fields.sprint_fire_nodes(pawn):
                if self._branches:
                    self.restore()
                self._native_lower(pawn, firing or (fields.get_offhand(pawn) is not None and fields.is_firing(fields.get_offhand(pawn))()))
                return
            key = self._owner_key(pawn)
            if None in key[:3]:
                self.restore()
                return
            skill = fields.action_skill(pawn)
            shield = bool(str(fields.get_context(fields.get_input(pc))) == 'Gladiator'
                          and skill is not None and str(skill.Class.Name) == 'GladiatorActionSkill'
                          and fields.skill_running(pawn)())
            dual = fields.get_offhand(pawn) is not None
            if key != self._keys or shield != self._shield_mode:
                self.restore()
                self._keys = key
                self._shield_mode = shield
            if firing:
                self._last_shot = now
            elif self._last_shot is None or now < self._last_shot or now - self._last_shot >= 0.18:
                # Every branch is lowered, so not a generator that stops at the first
                if any([branch.lower_pose(pawn, weapon, now) for branch in self._branches]):
                    return
                self._clear_branches()
                self._last_shot = None
                return
            if self._branches and firing and any(
                    branch._resolve(pawn, weapon) is None or
                    float(branch.node().NodeTotalWeight) <= 0.05 for branch in self._branches):
                self._clear_branches()  # native mode/tree changed on the same pawn
            if not self._branches:
                if any(branch._alias_links for branch in self._retired_aliases):
                    return
                profile = _select(pawn) if not dual else None
                profiles = _select_dual(pawn) if dual else ((profile,) if profile is not None else ())
                if not profiles:
                    return
                if any(branch._alias_blocked_node_address == _address(profile[0]) for branch in self._retired_aliases for profile in profiles):
                    return
                self._keys = key
                self._branches = tuple((_ShieldPose if shield else _AthenaTapPose)(*profile) for profile in profiles)
            if not all([branch.raise_pose(pawn, weapon, now) for branch in self._branches]):
                self._clear_branches()  # Never leave only part of a paired graph changed
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            self.restore()
