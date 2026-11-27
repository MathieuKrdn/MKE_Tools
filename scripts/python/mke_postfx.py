"""MKE Post FX: one Copernicus HDA with Redshift/Octane-style post effects.

Exposure / white balance, chromatic aberration, bloom, glow, lens flare
(streaks + ghosts), tone mapping, grade (lift/gamma/gain, contrast,
saturation, curve), vignette and film grain, in that order.

The HDA sits in the Copernicus Tab menu under Filters/Post, so it works as:
  * a Karma image filter (Image Filter LOP / Karma Render Settings > Filters):
    live in the Karma CPU/XPU viewport AND baked into husk renders,
  * a node in a slap comp block, or in any copnet on EXR renders (mke_comp).

Rebuild the asset from Houdini Indie (never Apprentice):
    hython -c "import mke_postfx; mke_postfx.build()"
"""
import os

import hou

TYPE_NAME = "MKE::postfx::1.0"
LABEL = "MKE Post FX"
HDA_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "otls", "cop_MKE.postfx.1.0.hdalc")

# (effect toggle, node fed by the chain, nodes of the effect in chain order)
# Each effect ends in a switch "sw_<name>" choosing bypass (0) or effect (1).


def _ch(name):
    return 'ch("../%s")' % name


def _expr(node, parm, expr):
    node.parm(parm).setExpression(expr, hou.exprLanguage.Hscript)


def _switch(sub, name, bypass, effect, toggle):
    sw = sub.createNode("switch", "sw_" + name)
    sw.setInput(0, bypass)
    sw.setInput(1, effect)
    _expr(sw, "input", _ch(toggle))
    return sw


def _network(sub):
    """Build the effect chain inside the subnet. Returns the last node."""
    src = sub.node("inputs")

    # --- Exposure & white balance ------------------------------------------
    expo = sub.createNode("bright", "exposure")
    expo.setInput(0, src)
    _expr(expo, "bright", 'pow(2, %s)' % _ch("exposure"))
    _expr(expo, "brighttintr", '(1 + 0.25 * %s) * ch("../filterr")' % _ch("temperature"))
    _expr(expo, "brighttintg", '(1 - 0.25 * %s) * ch("../filterg")' % _ch("tint"))
    _expr(expo, "brighttintb", '(1 - 0.25 * %s) * ch("../filterb")' % _ch("temperature"))
    expo.parm("scopergba").set(7)
    cur = _switch(sub, "color", src, expo, "enable_color")

    # --- Chromatic aberration ----------------------------------------------
    ca = sub.createNode("chromaticaberration", "chromatic_aberration")
    ca.setInput(0, cur)
    _expr(ca, "overallscale", '%s * 0.01' % _ch("ca_amount"))
    _expr(ca, "mode", _ch("ca_spectral"))
    _expr(ca, "numcolors", _ch("ca_samples"))
    _expr(ca, "pivotx", _ch("ca_centerx"))
    _expr(ca, "pivoty", _ch("ca_centery"))
    cur = _switch(sub, "ca", cur, ca, "enable_ca")
    lens_src = cur  # ghosts read the image before bloom/glow/streaks pile up

    # --- Bloom (tight, thresholded) ----------------------------------------
    bloom = sub.createNode("glow", "bloom")
    bloom.setInput(0, cur)
    for p, e in (("threshold", "bloom_threshold"), ("bright", "bloom_intensity"),
                 ("size", "bloom_radius"), ("satscale", "bloom_saturation"),
                 ("gaintintr", "bloom_tintr"), ("gaintintg", "bloom_tintg"),
                 ("gaintintb", "bloom_tintb")):
        _expr(bloom, p, _ch(e))
    cur = _switch(sub, "bloom", cur, bloom, "enable_bloom")

    # --- Glow (wide haze) --------------------------------------------------
    glow = sub.createNode("glow", "glow")
    glow.setInput(0, cur)
    for p, e in (("threshold", "glow_threshold"), ("bright", "glow_intensity"),
                 ("size", "glow_radius"), ("satscale", "glow_saturation"),
                 ("gaintintr", "glow_tintr"), ("gaintintg", "glow_tintg"),
                 ("gaintintb", "glow_tintb")):
        _expr(glow, p, _ch(e))
    cur = _switch(sub, "glow", cur, glow, "enable_glow")

    # --- Flare: streaks (star / anamorphic) --------------------------------
    star = sub.createNode("starglow", "flare_streaks")
    star.setInput(0, cur)
    for p, e in (("threshold", "streak_threshold"), ("streaks", "streak_count"),
                 ("streaklength", "streak_length"), ("brightness", "streak_intensity"),
                 ("angleoffset", "streak_angle"), ("enableaberration", "streak_aberration"),
                 ("uniformcolorr", "streak_tintr"), ("uniformcolorg", "streak_tintg"),
                 ("uniformcolorb", "streak_tintb")):
        _expr(star, p, _ch(e))
    cur = _switch(sub, "streaks", cur, star, "enable_streaks")

    # --- Flare: ghosts (highlights mirrored through the centre) ------------
    hi = sub.createNode("glow", "ghost_highlights")
    hi.setInput(0, lens_src)
    hi.parm("outputonlyglow").set(1)
    hi.parm("bright").set(1)
    _expr(hi, "threshold", _ch("ghost_threshold"))
    _expr(hi, "size", '%s * 0.5' % _ch("ghost_softness"))
    acc = None
    # -1.0 first: its full-frame data window is the one the adds keep
    for i, s in enumerate((-1.0, -0.45, -1.7)):
        xf = sub.createNode("xform", "ghost%d_mirror" % (i + 1))
        xf.setInput(0, hi)
        _expr(xf, "scale", '%g * (1 + %s)' % (s, _ch("ghost_spread")))
        xf.parm("rasterize").set(1)
        xf.parm("crop").set(1)
        xf.parm("border").set(1)  # constant black, no tiling
        if acc is None:
            acc = xf
        else:
            add = sub.createNode("blend", "ghost%d_add" % (i + 1))
            add.parm("mode").set(4)  # add
            add.parm("border").set(1)  # constant: never tile the smaller layer
            add.setInput(0, acc)
            add.setInput(1, xf)
            acc = add
    gblur = sub.createNode("blur", "ghost_blur")
    gblur.setInput(0, acc)
    _expr(gblur, "size", _ch("ghost_softness"))
    gtint = sub.createNode("bright", "ghost_tint")
    gtint.setInput(0, gblur)
    gtint.parm("scopergba").set(7)
    _expr(gtint, "bright", _ch("ghost_intensity"))
    for c in "rgb":
        _expr(gtint, "brighttint" + c, _ch("ghost_tint" + c))
    gadd = sub.createNode("blend", "ghost_add")
    gadd.parm("mode").set(4)  # add
    gadd.parm("border").set(1)
    gadd.parm("scopergba").set(7)
    gadd.setInput(0, cur)
    gadd.setInput(1, gtint)
    cur = _switch(sub, "ghosts", cur, gadd, "enable_ghosts")

    # --- Tone mapping ------------------------------------------------------
    tm = sub.createNode("tonemap", "tonemap")
    tm.setInput(0, cur)
    _expr(tm, "operator", _ch("tm_operator"))
    _expr(tm, "exposure", _ch("tm_exposure"))
    cur = _switch(sub, "tonemap", cur, tm, "enable_tonemap")

    # --- Grade: lift / gamma / gain / contrast, saturation, curve ----------
    cc = sub.createNode("colorcorrect", "lift_gamma_gain")
    cc.setInput(0, cur)
    for c in "rgb":
        _expr(cc, "master_add" + c, '%s + ch("../lift%s")' % (_ch("lift_master"), c))
        _expr(cc, "master_mult" + c, '%s * ch("../gain%s")' % (_ch("gain_master"), c))
        _expr(cc, "master_gamma" + c, '%s * ch("../gamma%s")' % (_ch("gamma_master"), c))
        _expr(cc, "master_contrast" + c, _ch("contrast"))
    sat = sub.createNode("hsv", "saturation")
    sat.setInput(0, cc)
    _expr(sat, "satscale", _ch("saturation"))
    curve = sub.createNode("remap", "curve")
    curve.setInput(0, sat)
    curve.parm("scopergba").set(7)
    curve.parm("method").set(2)  # extend: keep values above 1
    # link ramp keys to the HDA's curve (double quotes: # starts an hscript comment)
    hou.hscript('opmultiparm %s "ramp#pos" "../curve#pos" "ramp#value" "../curve#value" '
                '"ramp#interp" "../curve#interp"' % curve.path())
    _expr(curve, "ramp", _ch("curve"))
    for k in ("pos", "value", "interp"):  # links only cover instances created later
        _expr(curve, "ramp1" + k, _ch("curve1" + k))
    curve_sw = _switch(sub, "curve", sat, curve, "enable_curve")
    cur = _switch(sub, "grade", cur, curve_sw, "enable_grade")

    # --- Vignette ----------------------------------------------------------
    vig = sub.createNode("vignette", "vignette")
    vig.setInput(0, cur)
    _expr(vig, "bright", '1 - %s' % _ch("vig_intensity"))
    _expr(vig, "circle_radius", _ch("vig_radius"))
    _expr(vig, "blur", _ch("vig_softness"))
    _expr(vig, "circle_scalex", 'max(1, %s)' % _ch("vig_roundness"))
    _expr(vig, "circle_scaley", 'max(1, 2 - %s)' % _ch("vig_roundness"))
    cur = _switch(sub, "vignette", cur, vig, "enable_vignette")

    # --- Film grain (multiplicative, new pattern every frame) --------------
    noise = sub.createNode("fractalnoise", "grain_noise")
    noise.setInput(0, cur)  # size reference
    noise.parm("noisetype").set(4)  # white
    noise.parm("fractaltype").set(0)
    noise.parm("center").set(1)
    _expr(noise, "amp", _ch("grain_amount"))
    _expr(noise, "elementsize", '%s * 0.001' % _ch("grain_size"))
    _expr(noise, "offx", '$F * 0.1371 + ch("../grain_seed")')
    _expr(noise, "offy", '$F * 0.7193')
    gsoft = sub.createNode("blur", "grain_soften")
    gsoft.setInput(0, noise)
    gsoft.parm("units").set(1)  # pixels
    _expr(gsoft, "size_pixel", '%s * 0.5' % _ch("grain_size"))
    gmul = sub.createNode("blend", "grain_apply")
    gmul.parm("mode").set(5)  # multiply
    gmul.parm("scopergba").set(7)
    gmul.setInput(0, cur)
    gmul.setInput(1, gsoft)
    cur = _switch(sub, "grain", cur, gmul, "enable_grain")

    # --- Keep the original alpha (glows and streaks also write into it) -----
    alpha = sub.createNode("channelextract", "source_alpha")
    alpha.setInput(0, src)
    alpha.parm("channel").set(3)
    rgb = sub.createNode("rgbatorgb", "result_rgb")
    rgb.setInput(0, cur)
    keep = sub.createNode("rgbtorgba", "restore_alpha")
    keep.parm("premult").set(0)
    keep.setInput(0, rgb)
    keep.setInput(1, alpha)

    # --- Global mix / bypass -----------------------------------------------
    mix = sub.createNode("blend", "mix")
    mix.setInput(0, src)
    mix.setInput(1, keep)
    _expr(mix, "mask", _ch("mix"))
    out = _switch(sub, "bypass", mix, src, "bypass")
    return out


# --------------------------------------------------------------------------
# Interface
# --------------------------------------------------------------------------
F = hou.FloatParmTemplate
T = hou.ToggleParmTemplate


def _f(name, label, default, lo, hi, strict=False, help=None, off=None):
    p = F(name, label, 1, default_value=(default,), min=lo, max=hi,
          min_is_strict=strict, help=help)
    if off:
        p.setConditional(hou.parmCondType.DisableWhen, "{ %s == 0 }" % off)
    return p


def _rgb(name, label, default=(1, 1, 1), off=None, help=None):
    p = F(name, label, 3, default_value=default, min=0, max=1,
          look=hou.parmLook.ColorSquare, naming_scheme=hou.parmNamingScheme.RGBA,
          help=help)
    if off:
        p.setConditional(hou.parmCondType.DisableWhen, "{ %s == 0 }" % off)
    return p


def _tab(label, toggle, toggle_label, parms):
    folder = hou.FolderParmTemplate("tab_" + toggle, label,
                                    folder_type=hou.folderType.Tabs)
    folder.addParmTemplate(T(toggle, toggle_label, default_value=False))
    folder.addParmTemplate(hou.SeparatorParmTemplate("sep_" + toggle))
    for p in parms:
        folder.addParmTemplate(p)
    return folder


def _section(name, label, toggle, toggle_label, parms):
    """A collapsible sub-section with its own toggle (used inside tabs)."""
    folder = hou.FolderParmTemplate(name, label, folder_type=hou.folderType.Simple)
    folder.addParmTemplate(T(toggle, toggle_label, default_value=False))
    for p in parms:
        folder.addParmTemplate(p)
    return folder


def _interface():
    g = hou.ParmTemplateGroup()
    g.append(T("bypass", "Bypass All", default_value=False,
               help="Pass the image through untouched (A/B compare)."))
    g.append(F("mix", "Mix", 1, default_value=(1,), min=0, max=1,
               min_is_strict=True, max_is_strict=True,
               help="Dissolve between the original (0) and the result (1)."))
    g.append(hou.SeparatorParmTemplate("sep_top"))

    g.append(_tab("Color", "enable_color", "Enable Exposure & White Balance", [
        _f("exposure", "Exposure (stops)", 0, -5, 5, off="enable_color"),
        _f("temperature", "Temperature", 0, -1, 1, True, "Cool (-) to warm (+).", "enable_color"),
        _f("tint", "Tint", 0, -1, 1, True, "Green (-) to magenta (+).", "enable_color"),
        _rgb("filter", "Color Filter", off="enable_color"),
    ]))

    g.append(_tab("Bloom", "enable_bloom", "Enable Bloom", [
        _f("bloom_intensity", "Intensity", 1, 0, 5, off="enable_bloom"),
        _f("bloom_threshold", "Threshold", 1, 0, 5, off="enable_bloom",
           help="Only pixels brighter than this bloom."),
        _f("bloom_radius", "Radius", 0.02, 0, 0.2, off="enable_bloom",
           help="Size relative to the image."),
        _f("bloom_saturation", "Saturation", 1, 0, 2, off="enable_bloom"),
        _rgb("bloom_tint", "Tint", off="enable_bloom"),
        _section("glow_section", "Glow (wide haze)", "enable_glow", "Enable Glow", [
            _f("glow_intensity", "Intensity", 0.3, 0, 5, off="enable_glow"),
            _f("glow_threshold", "Threshold", 0.5, 0, 5, off="enable_glow"),
            _f("glow_radius", "Radius", 0.12, 0, 0.5, off="enable_glow"),
            _f("glow_saturation", "Saturation", 1, 0, 2, off="enable_glow"),
            _rgb("glow_tint", "Tint", off="enable_glow"),
        ]),
    ]))

    tab = hou.FolderParmTemplate("tab_lens", "Lens", folder_type=hou.folderType.Tabs)
    tab.addParmTemplate(_section("ca_section", "Chromatic Aberration", "enable_ca",
                                 "Enable Chromatic Aberration", [
        _f("ca_amount", "Amount", 0.5, 0, 5, off="enable_ca",
           help="Fringe size towards the edges, in % of the image."),
        _cond(T("ca_spectral", "Spectral (smooth rainbow)", default_value=True), "enable_ca"),
        _cond(hou.IntParmTemplate("ca_samples", "Spectral Samples", 1, default_value=(10,),
                                  min=3, max=32, min_is_strict=True), "enable_ca"),
        _cond(F("ca_center", "Center", 2, default_value=(0, 0), min=-1, max=1), "enable_ca"),
    ]))
    tab.addParmTemplate(_section("streak_section", "Flare Streaks", "enable_streaks",
                                 "Enable Streaks", [
        _f("streak_intensity", "Intensity", 0.3, 0, 5, off="enable_streaks"),
        _f("streak_threshold", "Threshold", 2, 0, 10, off="enable_streaks"),
        _cond(hou.IntParmTemplate("streak_count", "Streaks", 1, default_value=(6,), min=1,
                                  max=16, min_is_strict=True,
                                  help="2 = horizontal anamorphic streak, 4-8 = star."),
              "enable_streaks"),
        _f("streak_length", "Length", 0.15, 0, 1, off="enable_streaks"),
        _f("streak_angle", "Angle", 0, -180, 180, off="enable_streaks"),
        _cond(T("streak_aberration", "Rainbow Fringes", default_value=False), "enable_streaks"),
        _rgb("streak_tint", "Tint", off="enable_streaks"),
    ]))
    tab.addParmTemplate(_section("ghost_section", "Flare Ghosts", "enable_ghosts",
                                 "Enable Ghosts", [
        _f("ghost_intensity", "Intensity", 0.05, 0, 1, off="enable_ghosts"),
        _f("ghost_threshold", "Threshold", 3, 0, 20, off="enable_ghosts"),
        _f("ghost_spread", "Spread", 0, -0.5, 1, off="enable_ghosts"),
        _f("ghost_softness", "Softness", 0.05, 0, 0.2, off="enable_ghosts"),
        _rgb("ghost_tint", "Tint", (0.6, 0.8, 1.0), off="enable_ghosts"),
    ]))
    g.append(tab)

    tm = hou.MenuParmTemplate("tm_operator", "Operator",
                              ("0", "1", "2", "3", "4", "5"),
                              ("Reinhard", "Ward", "ACES Filmic", "Hable Filmic",
                               "Hable Filmic Updated", "Unreal"), default_value=2)
    g.append(_tab("Tone Map", "enable_tonemap", "Enable Tone Mapping", [
        _cond(tm, "enable_tonemap"),
        _f("tm_exposure", "Exposure", 0, -5, 5, off="enable_tonemap"),
    ]))

    curve = hou.RampParmTemplate("curve", "Curve", hou.rampParmType.Float,
                                 default_value=2, default_basis=hou.rampBasis.MonotoneCubic)
    g.append(_tab("Grade", "enable_grade", "Enable Grade", [
        _f("contrast", "Contrast", 1, 0, 2, off="enable_grade"),
        _f("saturation", "Saturation", 1, 0, 2, off="enable_grade"),
        _f("lift_master", "Lift", 0, -0.2, 0.2, off="enable_grade"),
        _rgb("lift", "Lift Color", (0, 0, 0), off="enable_grade"),
        _f("gamma_master", "Gamma", 1, 0.2, 3, off="enable_grade"),
        _rgb("gamma", "Gamma Color", off="enable_grade"),
        _f("gain_master", "Gain", 1, 0, 3, off="enable_grade"),
        _rgb("gain", "Gain Color", off="enable_grade"),
        _cond(T("enable_curve", "Enable Curve", default_value=False), "enable_grade"),
        curve,
    ]))

    g.append(_tab("Vignette", "enable_vignette", "Enable Vignette", [
        _f("vig_intensity", "Intensity", 0.4, 0, 1, off="enable_vignette"),
        _f("vig_radius", "Radius", 0.8, 0, 2, off="enable_vignette"),
        _f("vig_softness", "Softness", 0.5, 0, 1, off="enable_vignette"),
        _f("vig_roundness", "Roundness", 1, 0, 2, off="enable_vignette",
           help="1 = circle, below/above stretches it vertically/horizontally."),
    ]))

    g.append(_tab("Grain", "enable_grain", "Enable Film Grain", [
        _f("grain_amount", "Amount", 0.05, 0, 0.5, off="enable_grain"),
        _f("grain_size", "Size", 1, 0.5, 4, off="enable_grain", help="Grain size in pixels."),
        _f("grain_seed", "Seed", 0, 0, 100, off="enable_grain"),
    ]))
    return g


def _cond(p, toggle):
    p.setConditional(hou.parmCondType.DisableWhen, "{ %s == 0 }" % toggle)
    return p


# --------------------------------------------------------------------------
def add_to_karma(krs):
    """Insert an Image Filter LOP holding MKE Post FX above a Karma Render
    Settings LOP and register it there. Works live in the Karma viewport and
    is baked into husk renders. Returns the Post FX COP node."""
    filt = krs.parent().createNode("imagefilter", "postfx_filter")
    filt.setInput(0, krs.input(0))
    krs.setInput(0, filt)
    filt.setPosition(krs.position() + hou.Vector2(0, 1))
    # only the beauty: the HDA is RGBA, albedo/N are RGB AOVs (husk errors out)
    filt.parm("aovs").set("list")
    filt.parm("aovlist").set("C")
    fx = filt.node("filterlist1").createNode(TYPE_NAME, "postfx")

    count = krs.parm("cop_imagefilters")
    slot = next((i for i in range(1, count.eval() + 1)
                 if not krs.parm("cop_filter_%d" % i).eval()), None)
    if slot is None:
        count.set(count.eval() + 1)
        slot = count.eval()
    krs.parm("cop_filter_%d" % slot).set(filt.parm("primpath").eval())
    krs.parm("cop_filter_enable_%d" % slot).set(1)
    return fx


def addToKarma():
    """Menu entry: add Post FX above the selected Karma Render Settings LOP."""
    sel = [n for n in hou.selectedNodes()
           if n.type().name().startswith("karmarendersettings")]
    if not sel:
        hou.ui.displayMessage("Select a Karma Render Settings LOP first.", title=LABEL)
        return
    filt = add_to_karma(sel[0]).parent().parent()
    filt.setSelected(True, clear_all_selected=True)
    filt.setCurrent(True)
    hou.ui.setStatusMessage("MKE Post FX added on %s: tweak it there, the Karma "
                            "CPU/XPU viewport updates live." % filt.name())


HELP = """= MKE Post FX =

\"\"\"Redshift/Octane-style post effects for Karma renders and EXRs.\"\"\"

Order: Color (exposure, white balance) > Chromatic Aberration > Bloom > Glow >
Flare Streaks > Flare Ghosts > Tone Map > Grade (lift/gamma/gain, contrast,
saturation, curve) > Vignette > Grain. Every effect is off until its tab's
toggle is on, so the node is a pass-through by default. Alpha is kept.

== Live in Karma ==
MK Utils > Add Post FX to Karma Render Settings (select the Karma Render
Settings LOP first). It inserts an Image Filter LOP holding this node; the
Karma CPU/XPU viewport updates live and husk/Deadline renders bake it in.
The machine rendering needs MKE_Tools (the HDA) installed.

== On EXRs ==
In any copnet: File COP (C output) > MKE Post FX > ROP Image. In a
Copernicus comp from mke_comp, plug it between final_grade and OUT.
"""


def build(path=HDA_FILE):
    """Create the HDA from scratch and save it to MKE_Tools/otls."""
    if hou.licenseCategory() not in (hou.licenseCategoryType.Indie,
                                     hou.licenseCategoryType.Commercial):
        raise hou.Error("Build MKE Post FX from an Indie session, not %s"
                        % hou.licenseCategory())
    net = hou.node("/img").createNode("copnet", "mke_postfx_build")
    sub = net.createNode("subnet", "mke_postfx")
    sub.parm("inputs").set(1)
    sub.parm("inputlabel1").set("C")
    sub.parm("inputtype1").set("vector4")
    sub.parm("outputs").set(1)
    sub.parm("outputlabel1").set("C")
    sub.parm("outputtype1").set("vector4")
    g = _interface()
    for t in sub.parmTemplateGroup().entries():
        t.hide(True)
        g.append(t)
    sub.setParmTemplateGroup(g)
    last = _network(sub)
    sub.node("outputs").setInput(0, last)
    sub.layoutChildren()

    hda = sub.createDigitalAsset(name=TYPE_NAME, hda_file_name=path,
                                 description=LABEL, min_num_inputs=1, max_num_inputs=1)
    d = hda.type().definition()
    d.setParmTemplateGroup(g)
    d.setIcon("COP_glow")
    d.addSection("Tools.shelf", _shelf_tool())
    d.addSection("Help", HELP)
    d.setExtraFileOption("UnlockOnCreate", False)
    d.save(path, hda)
    net.destroy()
    return path


def _shelf_tool():
    return """<?xml version="1.0" encoding="UTF-8"?>
<shelfDocument>
  <tool name="$HDA_DEFAULT_TOOL" label="$HDA_LABEL" icon="$HDA_ICON">
    <toolMenuContext name="viewer"><contextNetType>COP</contextNetType></toolMenuContext>
    <toolMenuContext name="network"><contextOpType>$HDA_TABLE_AND_NAME</contextOpType></toolMenuContext>
    <toolSubmenu>Filters/Post</toolSubmenu>
    <toolSubmenu>MKE</toolSubmenu>
    <script scriptType="python"><![CDATA[import coptoolutils
coptoolutils.genericTool(kwargs, '$HDA_NAME')]]></script>
  </tool>
</shelfDocument>
"""
