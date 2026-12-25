"""Two looks for one asset, a light one to animate with and a full one to render, and one switch on a control.

    Viewport    small copies of the maps, no shine: loads in a moment, reads like the painted colours
    Render      full size maps with their shine, the meshes smoothed

Both looks share the same materials. Every file node keeps both paths as text and a choice node hands over the one that
is on, so Maya only loads the maps it shows. Everything is made of core nodes: it opens without a renderer, and
standardSurface materials render in Arnold and in Hardware 2.0 as they are.

    from Mutant_Tools.Dev.MayaMCP import look_switch
    look_switch.make_maps('D:/asset/maps')                      writes _viewport (1024) and _render next to the maps
    look_switch.build('Global_Ctrl', 'D:/asset/maps')           both looks and the switch, Global_Ctrl.Look
    look_switch.connect('Global_Ctrl')                          a rebuild made a new control: only the switch goes back
    look_switch.smooth('geo', 'Global_Ctrl')                    the render look smooths, Global_Ctrl.RenderSmooth times
    look_switch.no_render(['L_Leg_Ribbon'])                     helpers that have to stay out of a render

Why copies and not the painted files, which stay as they are:

- Viewport 2.0 clamps textures to 2048 by default, and that scrambles a bigger image that has no alpha channel (green
  stripes, black meshes). The copies always have one.
- A normal map can come with its green channel upside down. twist() tells from the map itself, and make_maps() turns
  the copy around.
- Normal and roughness maps are numbers, not colours: build() reads them as Raw, whatever the file rules say.
"""
import os
import re

from maya import cmds

try:
    from PySide6 import QtCore, QtGui
except ImportError:                                     # Maya 2024 and older
    from PySide2 import QtCore, QtGui

LOOKS = ('Viewport', 'Render')
FOLDERS = ('_viewport', '_render')
ATTR = 'Look'
SMOOTH = 'RenderSmooth'
HUB = 'Look_Switch'
KINDS = ('.png', '.tif', '.tiff', '.tga', '.jpg', '.jpeg', '.bmp')
NORMAL = re.compile('normal|nrm|nmap', re.I)
SHINE = {'standardSurface': 'specular', 'openPBRSurface': 'specularWeight', 'aiStandardSurface': 'specular'}


# ---------------------------------------------------------------- the maps

def _read(path):
    """Straight RGBA, 16 bit when the file is. Not with MImage: it multiplies the colours with the alpha, skips pixels
    when it shrinks and only knows 8 bit"""
    image = QtGui.QImage(path)
    if image.isNull():
        raise RuntimeError('cannot read ' + path)
    return image.convertToFormat(QtGui.QImage.Format_RGBA64 if image.depth() > 32 else QtGui.QImage.Format_RGBA8888)


def _shrink(image, size):
    """8 bit, the longest side at most `size`"""
    if max(image.width(), image.height()) > size:
        image = image.scaled(size, size, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
    return image.convertToFormat(QtGui.QImage.Format_RGBA8888)


def _opaque(image, flip=False):
    """solid alpha, and green the other way round if asked"""
    data, w, h = bytearray(image.constBits()), image.width(), image.height()
    wide = image.depth() // 32                          # bytes in one channel, 1 or 2
    for k in range(wide):
        data[3 * wide + k::4 * wide] = b'\xff' * (w * h)
        if flip:
            data[wide + k::4 * wide] = bytes(data[wide + k::4 * wide]).translate(bytes(255 - i for i in range(256)))
    return QtGui.QImage(bytes(data), w, h, w * 4 * wide, image.format()).copy()


def twist(path, size=1024, step=3):
    """How well red and green of a normal map belong to one surface, -1 to 1. Both are slopes of the same bumps, so how
    red changes upwards has to match how green changes sideways. Clearly under zero: green is upside down."""
    image = _shrink(_opaque(_read(path)), size)
    data, w, h = bytes(image.constBits()), image.width(), image.height()
    red, green, blue = data[0::4], data[1::4], data[2::4]
    ab = aa = bb = 0.
    for y in range(1, h - 1, step):
        row = y * w
        for i in range(row + 1, row + w - 1, step):
            if min(blue[i], blue[i - 1], blue[i + 1], blue[i - w], blue[i + w]) < 165 or \
                    (red[i] in (127, 128) and green[i] in (127, 128)):
                continue                                # steep, empty or flat: nothing to learn here
            a = (red[i - w] - 127.5) / blue[i - w] - (red[i + w] - 127.5) / blue[i + w]
            b = (green[i + 1] - 127.5) / blue[i + 1] - (green[i - 1] - 127.5) / blue[i - 1]
            if abs(a) < .5 and abs(b) < .5:             # more than that is the border of a UV shell
                ab, aa, bb = ab + a * b, aa + a * a, bb + b * b
    return ab / (aa * bb) ** .5 if aa and bb else 0.


def make_maps(folder, small=1024, flip=None, only=None, folders=FOLDERS):
    """Writes both copies of every image in the folder, as png with a solid alpha channel. `flip`: parts of the names
    of the normal maps whose green goes the other way, None finds out by itself. `only`: parts of the names to do.
    Returns {name: (width, height, twist or None, flipped)}. Run it again after somebody painted."""
    out = {}
    for sub in folders:
        if not os.path.isdir(os.path.join(folder, sub)):
            os.makedirs(os.path.join(folder, sub))
    for name in sorted(os.listdir(folder)):
        stem, ext = os.path.splitext(name)
        if name.startswith('.') or ext.lower() not in KINDS or (only and not any(k in name for k in only)):
            continue
        image = _read(os.path.join(folder, name))
        turned, score = False, None
        if NORMAL.search(stem):
            score = round(twist(os.path.join(folder, name)), 2)
            turned = score < -.1 if flip is None else any(k in name for k in flip)
        w, h = image.width(), image.height()
        image = _opaque(image, turned)
        for picture, sub in ((_shrink(image, small), folders[0]), (image, folders[1])):
            path = os.path.join(folder, sub, stem + '.png')
            if not picture.save(path, 'PNG'):
                raise RuntimeError('cannot write ' + path)
        out[name] = (w, h, score, turned)
    return out


# ---------------------------------------------------------------- the switch

def hub():
    """the node all looks read. It outlives the control, so a rebuild only has to plug the control in again"""
    if not cmds.objExists(HUB):
        cmds.createNode('network', n=HUB, ss=True)
    if not cmds.attributeQuery('keep', node=HUB, exists=True):
        # Maya deletes a node that loses its last input. Without this one the hub goes with the control, and with the
        # hub everything it drives and the values in there
        cmds.addAttr(HUB, ln='keep', at='message')
        cmds.connectAttr('defaultRenderGlobals.message', HUB + '.keep')
    for attr, kind in (('look', dict(at='enum', en=':'.join(LOOKS))), ('smooth', dict(at='long', min=0, max=3, dv=1))):
        if not cmds.attributeQuery(attr, node=HUB, exists=True):
            cmds.addAttr(HUB, ln=attr, k=True, **kind)
    return HUB


def _plug_in(ctrl, attr, to, **kind):
    """an attribute on the control, in the channel box but not keyable, that drives the hub"""
    plug = '{}.{}'.format(ctrl, attr)
    if not cmds.attributeQuery(attr, node=ctrl, exists=True):
        cmds.addAttr(ctrl, ln=attr, k=False, **kind)
        cmds.setAttr(plug, e=True, cb=True)
    if not cmds.isConnected(plug, to):
        cmds.connectAttr(plug, to, f=True)
    return plug


def connect(ctrl, attr=ATTR, smooth_attr=SMOOTH):
    """puts the switch on the control, and the smoothing when the meshes have it"""
    out = [_plug_in(ctrl, attr, hub() + '.look', at='enum', en=':'.join(LOOKS), dv=0)]
    if cmds.listConnections(HUB + '.smooth', s=False, d=True):
        out.append(_plug_in(ctrl, smooth_attr, HUB + '.smooth', at='long', min=0, max=3, dv=1))
    return out


def _node(kind, name):
    if cmds.objExists(name):
        cmds.delete(name)
    return cmds.createNode(kind, n=name, ss=True)


def differ(plug, viewport, render):
    """one number that is not the same in both looks"""
    was = cmds.listConnections(plug, s=True, d=False, type='condition') or []
    node = was[0] if was else _node('condition', re.sub(r'\W', '_', plug) + '_Look')
    cmds.setAttr(node + '.secondTerm', 0)
    cmds.setAttr(node + '.colorIfTrueR', viewport)
    cmds.setAttr(node + '.colorIfFalseR', render)
    for a, b in ((hub() + '.look', node + '.firstTerm'), (node + '.outColorR', plug)):
        if not cmds.isConnected(a, b):
            cmds.connectAttr(a, b, f=True)
    return node


def _materials(meshes):
    """materials on the meshes, all of the scene without a list"""
    if meshes:
        engines = cmds.listConnections(cmds.ls(meshes, dag=True, type='mesh', ni=True, l=True), type='shadingEngine')
    else:
        engines = cmds.ls(type='shadingEngine')
    out = []
    for engine in engines or []:
        for m in cmds.listConnections(engine + '.surfaceShader', s=True, d=False) or []:
            if m not in out:
                out.append(m)
    return out


def _files(material):
    return [n for n in cmds.listHistory(material) or [] if cmds.nodeType(n) == 'file']


def _is_colour(node):
    """True when the image is seen as a colour, False when it is used as numbers"""
    for plug in cmds.listConnections(node, s=False, d=True, p=True) or []:
        name = plug.split('.')[-1].lower()
        if 'color' in name and 'bump' not in name and cmds.nodeType(plug.split('.')[0]) != 'defaultTextureList':
            return True
    return False


def _path(folder, name, root):
    """root//rest: Maya looks for the rest in the current project when the root is not there"""
    path = os.path.join(folder, name).replace('\\', '/')
    root = (root or '').replace('\\', '/').rstrip('/')
    return root + '//' + path[len(root):].lstrip('/') if root and path.lower().startswith(root.lower() + '/') else path


def _text(node, attr, value):
    if not cmds.attributeQuery(attr, node=node, exists=True):
        cmds.addAttr(node, ln=attr, dt='string', usedAsFilename=True)
    cmds.setAttr('{}.{}'.format(node, attr), value, type='string')


def point(node, folder, root=None, folders=FOLDERS):
    """gives a file node the paths of both looks and the choice between them"""
    known = '{}.{}Map'.format(node, LOOKS[1].lower())
    now = cmds.getAttr(known if cmds.objExists(known) else node + '.fileTextureName') or ''
    name = os.path.basename(now.replace('\\', '/'))
    stem = os.path.splitext(name)[0]
    found = [os.path.join(folder, sub, stem + '.png') for sub in folders]
    if not stem or not all(os.path.exists(p) for p in found):
        return None
    colour = _is_colour(node)
    pick = (cmds.listConnections(node + '.fileTextureName', s=True, d=False, type='choice') or [None])[0]
    if not pick:
        pick = _node('choice', node + '_Look')
    for i, (look, path) in enumerate(zip(LOOKS, found)):
        _text(node, look.lower() + 'Map', _path(os.path.dirname(path), os.path.basename(path), root))
        if not cmds.isConnected('{}.{}Map'.format(node, look.lower()), '{}.input[{}]'.format(pick, i)):
            cmds.connectAttr('{}.{}Map'.format(node, look.lower()), '{}.input[{}]'.format(pick, i), f=True)
    for a, b in ((hub() + '.look', pick + '.selector'), (pick + '.output', node + '.fileTextureName')):
        if not cmds.isConnected(a, b):
            cmds.connectAttr(a, b, f=True)
    cmds.setAttr(node + '.ignoreColorSpaceFileRules', 1)
    cmds.setAttr(node + '.colorSpace', 'sRGB' if colour else 'Raw', type='string')
    return name


def build(ctrl, folder, root=None, meshes=None, shine=0., folders=FOLDERS):
    """Both looks on the materials of the meshes (all materials without a list) and the switch on the control. The file
    nodes keep the name of their image, the folder is new. `shine`: how much of it the viewport look keeps. `root`: the
    project folder, see _path. Returns (file nodes done, file nodes whose copies are missing)"""
    done, missing = [], []
    for material in _materials(meshes):
        files = _files(material)
        for node in files:
            if node not in done and node not in missing:
                (done if point(node, folder, root, folders) else missing).append(node)
        attr = SHINE.get(cmds.nodeType(material))
        if files and attr:
            plug = '{}.{}'.format(material, attr)
            known = cmds.listConnections(plug, s=True, d=False, type='condition')
            differ(plug, shine, cmds.getAttr(known[0] + '.colorIfFalseR') if known else cmds.getAttr(plug))
    if ctrl:
        connect(ctrl)
    return done, missing


def smooth(meshes, ctrl=None):
    """The render look shows the meshes smoothed, as if somebody had pressed 3. Hardware 2.0 and Arnold render it."""
    level, show = HUB + '_Level', HUB + '_Display'
    if not cmds.objExists(level):
        for name in (level, show):
            _node('condition', name)
        cmds.connectAttr(hub() + '.look', level + '.firstTerm')
        cmds.setAttr(level + '.secondTerm', 1)
        cmds.connectAttr(HUB + '.smooth', level + '.colorIfTrueR')
        cmds.setAttr(level + '.colorIfFalseR', 0)
        cmds.connectAttr(level + '.outColorR', show + '.firstTerm')
        cmds.setAttr(show + '.operation', 2)
        cmds.setAttr(show + '.colorIfTrueR', 2)
        cmds.setAttr(show + '.colorIfFalseR', 0)
    shapes = cmds.ls(meshes, dag=True, type='mesh', ni=True, l=True) or []
    for shape in shapes:
        for node, attr in ((level, 'smoothLevel'), (show, 'displaySmoothMesh')):
            if not cmds.isConnected(node + '.outColorR', '{}.{}'.format(shape, attr), ignoreUnitConversion=True):
                cmds.connectAttr(node + '.outColorR', '{}.{}'.format(shape, attr), f=True)
    if ctrl:
        connect(ctrl)
    return shapes


def no_render(nodes):
    """Helpers that belong to the viewport only: out of every render, and gone while the render look is on. Shapes or
    transforms, names or patterns"""
    show = HUB + '_Helpers'
    if not cmds.objExists(show):
        _node('condition', show)
        cmds.connectAttr(hub() + '.look', show + '.firstTerm')
        cmds.setAttr(show + '.colorIfTrueR', 1)
        cmds.setAttr(show + '.colorIfFalseR', 0)
    shapes = cmds.ls(cmds.ls(nodes, l=True) or [], dag=True, s=True, ni=True, l=True) or []
    for shape in shapes:
        for attr in ('primaryVisibility', 'castsShadows', 'receiveShadows', 'visibleInReflections',
                     'visibleInRefractions'):
            plug = '{}.{}'.format(shape, attr)
            if cmds.objExists(plug) and cmds.getAttr(plug, settable=True):
                cmds.setAttr(plug, 0)
        if not cmds.listConnections(shape + '.lodVisibility', s=True, d=False):
            cmds.connectAttr(show + '.outColorR', shape + '.lodVisibility')
    return shapes
