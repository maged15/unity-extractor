"""Names of Unity's humanoid curves, in the order the engine numbers them (HumanTrait.MuscleName and the root, goal and finger curves)."""


def _names():
    move = lambda stem: [f'{stem}T.{a}' for a in 'xyz'] + [f'{stem}Q.{a}' for a in 'xyzw']
    out = move('Motion') + move('Root')
    for limb in ('LeftFoot', 'RightFoot', 'LeftHand', 'RightHand'):
        out += move(limb)
    for bone in ('Spine', 'Chest', 'UpperChest'):
        out += [f'{bone} Front-Back', f'{bone} Left-Right', f'{bone} Twist Left-Right']
    for bone in ('Neck', 'Head'):
        out += [f'{bone} Nod Down-Up', f'{bone} Tilt Left-Right', f'{bone} Turn Left-Right']
    for side in ('Left', 'Right'):
        out += [f'{side} Eye Down-Up', f'{side} Eye In-Out']
    out += ['Jaw Close', 'Jaw Left-Right']
    for s in ('Left', 'Right'):
        out += [f'{s} Upper Leg Front-Back', f'{s} Upper Leg In-Out', f'{s} Upper Leg Twist In-Out', f'{s} Lower Leg Stretch', f'{s} Lower Leg Twist In-Out', f'{s} Foot Up-Down', f'{s} Foot Twist In-Out', f'{s} Toes Up-Down']
    for s in ('Left', 'Right'):
        out += [f'{s} Shoulder Down-Up', f'{s} Shoulder Front-Back', f'{s} Arm Down-Up', f'{s} Arm Front-Back', f'{s} Arm Twist In-Out', f'{s} Forearm Stretch', f'{s} Forearm Twist In-Out', f'{s} Hand Down-Up', f'{s} Hand In-Out']
    for s in ('Left', 'Right'):
        for f in ('Thumb', 'Index', 'Middle', 'Ring', 'Little'):
            out += [f'{s}Hand.{f}.1 Stretched', f'{s}Hand.{f}.Spread', f'{s}Hand.{f}.2 Stretched', f'{s}Hand.{f}.3 Stretched']
    for bone in ('Spine', 'Chest', 'UpperChest', 'Neck', 'Head', *(f'{s}{b}' for s in ('Left', 'Right') for b in ('UpperLeg', 'LowerLeg', 'Foot', 'Toes')),
                 *(f'{s}{b}' for s in ('Left', 'Right') for b in ('Shoulder', 'UpperArm', 'LowerArm', 'Hand'))):
        out += [f'{bone}TDOF.{a}' for a in 'xyz']
    return out


NAMES = _names()
