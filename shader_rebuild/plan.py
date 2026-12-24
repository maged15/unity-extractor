"""Per-pass variant plans: which keyword combinations ship, how to declare and select them.

A shipped pass stores each stage's variants separately, keyed only by the keywords that stage
depends on (forward-base VehicleShader: 128 vertex variants, 64 fragment). The full combinations the
pass supports are the joins of those per-stage sets that restrict back to a shipped variant in every
stage. Keywords are declared as `multi_compile` groups of mutually exclusive keywords recovered from
those combinations; when a pass's local-keyword product is too large to enumerate (TVE vegetation),
its local keywords become `shader_feature_local` and the shipped combinations are listed in a
ShaderVariantCollection -- the mechanism the shipped game itself uses for its GPU particle shaders.
Either way an editor stripper keeps exactly the shipped combinations.
"""
from __future__ import annotations

import collections
import math
from dataclasses import dataclass, field

import unity_shader as us

ENUMERATION_LIMIT = 100_000
LOCAL_FLAG = 1
SM4 = {15, 17, 19}
SM5 = {16, 18, 20, 21, 22}


@dataclass
class PassPlan:
    stages: dict                  # stage -> list[Variant]
    relevant: dict                # stage -> set of keywords the stage varies on
    combos: set                   # full shipped keyword combinations
    declarations: list = field(default_factory=list)
    shader_feature: bool = False
    targets: list = field(default_factory=list)
    defined: set = field(default_factory=set)      # keywords left out because Unity defines them for the pass itself


def join(stage_sets: dict) -> set:
    stages = list(stage_sets.values())
    relevant = [set().union(*s) for s in stages]
    combos = {frozenset()}
    seen = set()
    for sets, rel in zip(stages, relevant):
        # Shared keywords must agree in both stages. Adding one absent from an
        # earlier stage would fail that stage's final projection check anyway.
        # Index this projection to avoid a Cartesian scan of large TVE stages.
        shared = seen & rel
        by_shared = collections.defaultdict(list)
        for v in sets:
            by_shared[frozenset(v & shared)].append(v)
        combos = {c | v for c in combos for v in by_shared[frozenset(c & shared)]}
        seen |= rel
    return {c for c in combos if all((c & rel) in sets for sets, rel in zip(stages, relevant))}


def groups(combos: set, keywords: set) -> list[list[str]]:
    """Mutually exclusive keyword groups covering `combos`, most frequent keywords first.

    "Exactly one of" groups come first: mutually exclusive keywords that together occur in every
    combination (a forward-add pass's light type). They are what the original declarations were
    (multi_compile_fwdadd), and they have no "off" state -- a greedy grouping by frequency would
    mix them with other keywords and invent combinations with no light type at all.
    """
    together = collections.defaultdict(set)
    count = collections.Counter()
    for c in combos:
        for k in c:
            together[k] |= c - {k}
            count[k] += 1

    def exact_cover(remaining: set):
        projected = [c & remaining for c in combos]
        if not projected or any(not c for c in projected):
            return None

        def search(chosen: frozenset):
            uncovered = next((c for c in projected if not (c & chosen)), None)
            if uncovered is None:
                return chosen
            for k in sorted(uncovered, key=lambda k: (-count[k], k)):
                if not any(k in together[o] for o in chosen):
                    found = search(chosen | {k})
                    if found:
                        return found
            return None

        return search(frozenset())

    result: list[list[str]] = []
    remaining = set(keywords)
    while (cover := exact_cover(remaining)) is not None:
        result.append(sorted(cover, key=lambda k: (-count[k], k)))
        remaining -= cover
    exact = len(result)
    for k in sorted(remaining, key=lambda k: (-count[k], k)):
        for g in result[exact:]:
            if not any(other in together[k] for other in g):
                g.append(k)
                break
        else:
            result.append([k])
    return result


def plan_pass(blob, pass_tree: dict, keyword_names: list, keyword_flags: list, more=()) -> PassPlan | None:
    """`more`: the same four things of other copies of the shader, built with other variants."""
    stages = {}
    for stage in us.STAGES:
        variants = us.stage_variants(blob, pass_tree, stage, keyword_names)
        have = {v.keywords for v in variants}
        for b, p, n, _ in more:
            new = [v for v in us.stage_variants(b, p, stage, n) if v.keywords not in have]
            variants += new
            have |= {v.keywords for v in new}
        if variants:
            stages[stage] = variants
    if not stages:
        return None
    # Some games list Unity's pass macros as keywords of every variant. Unity defines the macro from the pass's LightMode by itself,
    # and with a keyword of that name declared, a variant without the keyword enabled no longer compiles; the game enables none.
    everywhere = frozenset.intersection(*(frozenset(v.keywords) for vs in stages.values() for v in vs))
    defined = {k for k in everywhere if k.startswith('UNITY_PASS_')}
    for vs in stages.values():
        for v in vs:
            v.keywords = frozenset(v.keywords) - defined
    sets = {s: {v.keywords for v in vs} for s, vs in stages.items()}
    combos = join(sets)
    if not combos:
        raise ValueError('stage variant sets do not join')
    relevant = {s: set().union(*v) for s, v in sets.items()}
    plan = PassPlan(stages=stages, relevant=relevant, combos=combos, defined=defined)

    local = {k for n, flags in ((keyword_names, keyword_flags), *(m[2:] for m in more)) for k, f in zip(n, flags) if f & LOCAL_FLAG}
    universe = set().union(*combos)
    special = {'INSTANCING_ON'} & universe
    ordinary = universe - special
    local_groups = groups({c & local for c in combos}, ordinary & local)
    global_groups = groups({c - local for c in combos}, ordinary - local)

    # A group every shipped combination uses has no "off" state (a forward-base pass is always
    # DIRECTIONAL): declared without `_`, as Unity's own multi_compile_fwdbase does. An `_` would add
    # variants the game never had -- the player build strips them, but the editor compiles them for
    # its own views.
    def always_on(g):
        return all(c & set(g) for c in combos)

    product = math.prod(len(g) + (0 if always_on(g) else 1) for g in local_groups + global_groups)
    product *= 2 if special else 1
    plan.shader_feature = product > ENUMERATION_LIMIT
    if special:
        plan.declarations.append('#pragma multi_compile_instancing')
    if 'PROCEDURAL_INSTANCING_ON' in universe:
        plan.declarations.append('#pragma instancing_options procedural:shipped_procedural_setup')
    for g in global_groups:
        plan.declarations.append('#pragma multi_compile ' + ('' if always_on(g) else '_ ') + ' '.join(g))
    for g in local_groups:
        # shader_feature cannot declare an always-on keyword (one keyword implies `_`)
        directive = 'shader_feature_local' if plan.shader_feature and not always_on(g) else 'multi_compile_local'
        plan.declarations.append(f'#pragma {directive} ' + ('' if always_on(g) else '_ ') + ' '.join(g))

    # shader model: 4.0 unless a variant needs 5.0; a mixed pass gets 5.0 only where it shipped it
    kinds = {v.gpu_type for vs in stages.values() for v in vs}
    made = [v.program for vs in stages.values() for v in vs if getattr(v, 'program', None) is not None]
    if made and len(made) < sum(map(len, stages.values())):
        raise ValueError('pass with programs of both Direct3D 11 and 12')
    if made:
        import cross
        newer = any(cross.SM5.search('\n'.join([*v.program.lines, *(r.text for r in v.program.resources.values())])) for vs in stages.values() for v in vs)
        plan.targets = ['#pragma target 5.0' if newer else '#pragma target 4.0']
        needs = sorted(set().union(*(getattr(p, 'needs', ()) for p in made)))
        if needs:                                                    # what only Unity's newer compiler takes
            plan.targets += ['#pragma use_dxc', '#pragma require ' + ' '.join(needs)]
    elif kinds <= SM4:
        plan.targets = ['#pragma target 4.0']
    elif kinds <= SM5 or not (kinds & SM4):
        plan.targets = ['#pragma target 5.0']
    else:
        sm5 = {frozenset(v.keywords) for vs in stages.values() for v in vs if v.gpu_type in SM5}
        deciding = [k for k in universe if all(k in s for s in sm5)
                    and not any(k in v.keywords for vs in stages.values() for v in vs if v.gpu_type in SM4)]
        if not deciding:
            raise ValueError('pass mixes shader models without a deciding keyword')
        plan.targets = ['#pragma target 4.0', f'#pragma target 5.0 {deciding[0]}']
    return plan


def unused_keyword_declarations(keyword_names: list, keyword_flags: list, used: set) -> list[str]:
    """Declare keywords the shipped shader lists but no shipped variant uses.

    They stay in the shader's keyword space (so materials keep them as valid keywords, as in the
    shipped game) without generating variants: shader_feature only compiles what materials use,
    and the stripper keeps only shipped combinations anyway.
    """
    lines = []
    for k, f in zip(keyword_names, keyword_flags):
        if k in used:
            continue
        lines.append(('#pragma shader_feature_local _ ' if f & LOCAL_FLAG else '#pragma shader_feature _ ') + k)
    return lines


def condition(keywords: frozenset, relevant: set) -> str:
    terms = [f'defined({k})' if k in keywords else f'!defined({k})' for k in sorted(relevant)]
    return ' && '.join(terms) if terms else '1'
