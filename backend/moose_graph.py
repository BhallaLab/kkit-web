"""Extract a node/edge graph description from a live MOOSE chemical model.

This is NOT a persisted file format -- it's just the API response shape used
to draw the React Flow canvas. Persistence goes through moose.loadModel
(legacy .g import) and moose.writeSBML/readSBML (native save/load).
"""
import colorsys
import math
import re

import moose

_HSL_RE = re.compile(r"^hsl\(\s*([\d.]+)\s*,\s*([\d.]+)%\s*,\s*([\d.]+)%\s*\)$", re.IGNORECASE)


def normalize_color(value):
    """The frontend's color picker offers CSS hsl(...) swatches (see
    colorUtils.js's RAINBOW_16) -- moose.writeSBML's own color parser only
    understands a #hex string, a plain color name, or a bare comma-
    separated r,g,b tuple (verified directly: an hsl(...) string crashes
    it -- colorCheck strips only bracket characters before splitting on
    commas and calling int() on each piece, so "hsl(0, 70%, 50%)" becomes
    "hsl0, 70%, 50%" -> int("hsl0") -> ValueError). Converting to #hex here,
    at the single point every color is actually stored (create_info, and
    server.py's update-field path), keeps every other color-consuming path
    (SBML save foremost) working with a format moose can always handle."""
    if not isinstance(value, str):
        return value
    m = _HSL_RE.match(value.strip())
    if not m:
        return value
    h, s, l = (float(x) for x in m.groups())
    r, g, b = colorsys.hls_to_rgb(h / 360.0, l / 100.0, s / 100.0)
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))

# CubeMesh has no native "diameter" -- kkit's classic convention treats a
# compartment's size as a sphere-equivalent diameter for display/editing
# purposes even though it's cube-shaped, so this is a derived, invertible
# convenience rather than a real geometric property of the mesh.
def volume_to_diameter(volume):
    return (6.0 * volume / math.pi) ** (1.0 / 3.0)


def diameter_to_volume(diameter):
    return (math.pi / 6.0) * diameter ** 3


def _info(path):
    if not moose.exists(path + "/info"):
        return {
            "x": 0.0, "y": 0.0, "color": "white", "textColor": "black", "notes": "",
            "width": 0.0, "height": 0.0, "flipped": False, "parentSide": "",
        }
    info = moose.element(path + "/info")
    return {
        "x": info.x,
        "y": info.y,
        # An Annotator info element that exists (this branch) but whose
        # own .color was never explicitly written can come back as an
        # empty string, not "white" the way create_info's own default
        # would give it -- the frontend's own CSS then sees
        # `background: ''` (silently ignored, no fill at all) while the
        # entity's own name text still renders on top, reading as "an
        # icon with no icon, just its name" (verified directly: this is
        # what nodes.jsx's EnzNode -- and, to the same degree, any other
        # node type whose own background comes straight from this field
        # -- was showing for exactly the entities whose info element
        # existed without ever having a color set on it). The `not
        # moose.exists(...)` branch above already treats "no info at
        # all" as "white" -- this keeps "info exists but color was never
        # set" consistent with that, rather than passing the empty value
        # straight through unexamined.
        "color": info.color or "white",
        "textColor": info.textColor,
        "notes": info.notes,
        # Annotator's own native width/height fields ("typically display
        # width/height") -- only meaningful for group/compartment nodes, but
        # harmless (just unused) on everything else.
        "width": info.width,
        "height": info.height,
        # Likewise flipped/parentSide -- only meaningful for pool/reac/enz/
        # concchan/func-type nodes (parentSide only for enz/concchan), but
        # harmless (just unused) on group/compartment/stim.
        "flipped": bool(info.flipped),
        "parentSide": info.parentSide,
    }


def create_info(path, x, y, color="white", notes="", width=0.0, height=0.0,
                 flipped=False, parent_side=""):
    info = moose.Annotator(path + "/info")
    info.x = x
    info.y = y
    info.color = normalize_color(color)
    info.textColor = "black"
    info.notes = notes
    info.width = width
    info.height = height
    info.flipped = flipped
    info.parentSide = parent_side
    return info


def _node(elem, node_type, extra=None):
    node = {
        "id": elem.path,
        "type": node_type,
        "name": elem.name,
        **_info(elem.path),
    }
    if extra:
        node.update(extra)
    return node


_CONTAINER_CLASSES = ("Neutral", "CubeMesh")


def _canonical_model_path(model_path):
    """`model_path` as passed around this whole file is the bare
    f"/model_{n}" string _new_model_path() hands out, with no array-index
    suffix -- but every LIVE moose element's own .path always has one
    (e.g. "/model_6[0]"), so a plain string comparison between the two
    never matches (verified directly against the currently-installed
    moose). Every "walk up to model_path" loop below used to rely on
    exactly that comparison to know when it had reached the model's own
    root and should stop -- silently never matching meant the walk went
    one step too far, onto the root element itself, which is a plain
    Neutral and so (wrongly) satisfies container_parent_id's own "is this
    a container" check too -- concretely, a top-level COMPARTMENT's own
    parent came back as the bare model root's id instead of None, which
    isn't a real node build_graph ever emits, so the frontend (React
    Flow) silently dropped that compartment -- and everything nested
    inside it -- from rendering entirely. Resolved to this canonical,
    already-[0]-suffixed form once, wherever `model_path` is used as a
    stopping point, so the comparison actually matches."""
    return moose.element(model_path).path


def container_parent_id(path, model_path):
    """Walks up from `path` to the nearest ancestor that's a recognized
    container -- a plain Neutral "group", or a CubeMesh "compartment" --
    stopping at the model root (never treated as a container itself, even
    though it's technically also a bare Neutral) so a top-level compartment
    correctly gets no parent at all (compartments never nest).

    This is a node's own immediate parent in the ordinary case (a plain
    pool/reac, or a group sitting directly in a compartment or another
    group). It takes more than one hop for an enzyme (parented under its
    substrate pool, not a container) and an enzyme's hidden complex pool
    (parented under the enzyme itself) -- both walk past those non-container
    ancestors to whatever group/compartment they conceptually belong to.
    """
    model_path = _canonical_model_path(model_path)
    elem = moose.element(path).parent
    while elem.path not in (model_path, "/"):
        if elem.className in _CONTAINER_CLASSES:
            return elem.path
        elem = elem.parent
    return None


def detect_existing_plots(model_path):
    """kkit's own .g format already tracks which pools are plotted, in two
    fixed top-level folders alongside the compartment(s) -- "graphs" (plot
    window 1) and "moregraphs" (window 2), each holding Table2 objects that
    request a pool's concentration. Verified directly against several kkit11
    example files (feedback.g, inhib_fb.g, pkc.g): a Table's own
    requestOut neighbor is exactly the plotted pool. Read back here so a
    freshly-loaded model shows the same molecules already marked as plotted
    in the original file, instead of starting with nothing plotted."""
    result = {}
    for window, folder in ((1, "graphs"), (2, "moregraphs")):
        base = f"{model_path}/{folder}"
        if not moose.exists(base):
            continue
        for tab in moose.wildcardFind(base + "/##[ISA=Table2]"):
            tab = moose.element(tab)
            targets = tab.neighbors["requestOut"]
            if len(targets) == 1:
                result[moose.element(targets[0]).path] = window
    return result


def is_enz_complex(path):
    """The hidden "cplx" pool an explicit-complex enzyme owns (created
    alongside it in create_enz, or already present in a loaded .g/SBML file)
    is structurally nested directly under its parent Enz element -- that
    nesting, not the name, is the reliable signal (verified directly: an
    Enz's own cplx pool's .parent.className is "Enz"; a plain pool's parent
    is a Neutral/compartment).

    A model round-tripped through SBML has no Enz element to nest under
    (moose.io.sbml's reader currently reconstructs an explicit-complex
    enzyme as a plain pool plus two plain Reacs, not a real EnzBase -- see
    its own writer.py comment on the 'enzComplex' annotation field), so the
    writer instead tags that pool's own SBML annotation and the reader
    marks it back via the otherwise-unused Annotator 'icon' field -- a
    second, non-structural signal checked here as a fallback."""
    p = moose.element(path)
    parent = p.parent
    if parent is not None and "Enz" in parent.className:
        return True
    return moose.exists(path + "/info") and moose.element(path + "/info").icon == "enzComplex"


def compartment_name(path, model_path):
    """Name of the nearest enclosing CubeMesh, walking up from `path`."""
    model_path = _canonical_model_path(model_path)
    elem = moose.element(path).parent
    while elem.path not in (model_path, "/"):
        if elem.className == "CubeMesh":
            return elem.name
        elem = elem.parent
    return None


def name_path(path, model_path):
    """A stable, session-independent identifier for `path`: a tuple of
    names from the enclosing compartment down to this object. Used (instead
    of MOOSE's own idValue, verified to be a global, ever-incrementing
    counter that differs across sessions/reloads -- even reloading the same
    file twice gives different idValues) to match a live object to its SBML
    representation, or vice versa.

    Deliberately mirrors exactly what's reconstructable from the *SBML*
    side (see server.py's _SbmlNamePaths), not a naive "walk every
    ancestor": an enzyme has no container of its own in kkit (it's
    structurally parented under its substrate pool), so its path is that
    pool's path plus its own name -- the only placement SBML can express
    for it too, via the moose:enzyme annotation. An enzyme's complex pool
    is neither an SBML group member nor does it carry any back-reference to
    its enzyme, so it collapses to just (compartment, own name), same as
    any other non-grouped pool -- matching it via its full live nesting
    would have no SBML-side counterpart to agree with.
    """
    elem = moose.element(path)
    if is_enz_complex(path):
        return (compartment_name(path, model_path), elem.name)
    if elem.className in ("Enz", "MMenz", "ConcChan"):
        # A ConcChan is structurally nested under its "parent" pool exactly
        # like an enzyme is under its substrate -- and on the SBML side it
        # round-trips the same way an MM enzyme does (as a <reaction> with a
        # single modifier species, no dedicated moose:enzyme-style tag of
        # its own -- verified directly), so it needs the same treatment
        # here as Enz/MMenz for the two sides to agree.
        return name_path(elem.parent.path, model_path) + (elem.name,)

    model_path = _canonical_model_path(model_path)
    names = [elem.name]
    cur = elem.parent
    # Also stops at "/" (the absolute root), same safety net
    # container_parent_id/compartment_name both already have -- without
    # it, an element whose ancestry never actually reaches `model_path`
    # (verified directly: a real case with a genuine SBML file) walks
    # PAST the real root and keeps calling .parent on it forever (MOOSE's
    # own Neutral::parent just warns "tried to take parent of root" and
    # returns root again, it doesn't raise), looping indefinitely while
    # `names` grows without bound -- this is exactly what ran the backend
    # process up to ~2GB RAM and multiple GB of repeated warning-spam log
    # output before it had to be killed. The _canonical_model_path call
    # above fixes the underlying mismatch that made this loop (and
    # container_parent_id's/compartment_name's) never match `model_path`
    # in the first place -- without it, this would have kept silently
    # appending one extra, spurious leading segment (the bare model
    # root's own name) to every name_path tuple this whole time, not just
    # relying on the "/" safety net to merely avoid hanging.
    while cur.path not in (model_path, "/"):
        names.append(cur.name)
        cur = cur.parent
    names.reverse()
    return tuple(names)


_MICROMOLAR = "µM"


def _reac_orders(elem):
    """Number of substrate/product connections -- the reaction's forward/
    backward "order" in kkit's own sense (xreac.g's find_reac_order),
    used both for the Kd/Keq calculation and for picking the right
    concentration-power unit label on Kf/Kb. Counts duplicates (a
    stoichiometry > 1 connection is multiple separate messages, see
    build_graph's own edge-counting), matching find_reac_order's own
    plain message count."""
    return len(elem.neighbors["sub"]), len(elem.neighbors["prd"])


def _conc_scale(order):
    """The mM<->uM conversion factor for a rate constant of this reaction
    order -- one factor of 1000 per concentration power beyond the first
    (order 0 or 1 has no concentration dependence at all, so no scaling
    applies). Unlike a plain concentration (Pool.conc, Enz.Km: uM value =
    mM value * 1000, a positive power of concentration), Reac.Kf/Kb carry
    a *negative* power of concentration -- conc^-(order-1) (verified
    directly: MOOSE's own Reac.Kf is the order-scaled, mM-based field
    that numKf is derived *from*, not the other way around) -- so
    converting mM -> uM divides by this factor, and uM -> mM (see
    update_reac) multiplies by it; both are the inverse of what a plain
    concentration's conversion does."""
    return 1000.0 ** max(order - 1, 0)


def _rate_unit_label(order, per_molecule):
    """Matches xreac.g's dump_units/dump_num_units exactly: order 0 or 1
    is a plain rate (s^-1, no concentration term); order >= 2 needs
    (order-1) inverse powers of concentration alongside it -- in # units
    for numKf/numKb, in uM for the concentration-based Kf/Kb."""
    if order < 2:
        return "s^-1"
    conc = "#" if per_molecule else _MICROMOLAR
    return f"{conc}^-{order - 1}.s^-1"


def describe_pool(path, plot_window=None):
    p = moose.element(path)
    return _node(p, "pool", {
        "n": p.n,
        "nInit": p.nInit,
        # Native MOOSE units (mM) -- unconverted. The frontend's own units
        # module (see unitConversions.js) applies whatever concentration
        # unit the Units menu currently has selected, both for display
        # (PropertiesMenuBox) and for plots; this backend response is
        # deliberately unit-choice-agnostic so it never needs to know what
        # that selection currently is.
        "conc": p.conc,
        "concInit": p.concInit,
        "diffConst": p.diffConst,
        "motorConst": p.motorConst,
        "volume": p.volume,
        "isBuffered": p.isBuffered,
        "isEnzComplex": is_enz_complex(path),
        "plotWindow": plot_window,
    })


def _kd_value(sub_order, prd_order, kf_native, kb_native):
    """kd (or Keq, when sub_order == prd_order) for a reaction whose
    forward/backward rates are kf_native/kb_native (raw MOOSE-native
    values, mM-based -- NOT display-unit-scaled; the frontend rescales the
    result the same "plain concentration" way it rescales Pool.conc,
    unrelated to whatever order-dependent rate-constant scaling Kf/Kb
    themselves need) -- ported from xreac.g's do_update_reac_scaling. Same
    order both ways is a dimensionless equilibrium constant (Keq = kf/kb,
    units cancel); different orders is a real Kd with concentration units,
    taking the (sub_order - prd_order)-th root of kb/kf so the units come
    out to a single concentration power regardless of the reaction's
    order. None when there isn't a meaningful ratio yet (a rate of exactly
    zero, or -- physically impossible for non-negative rates, but guarded
    anyway -- a negative one)."""
    if sub_order == prd_order:
        return kf_native / kb_native if kb_native != 0 else None
    if kf_native == 0:
        return None
    ratio = kb_native / kf_native
    if ratio < 0:
        return None
    exponent = 1.0 / (sub_order - prd_order)
    # An irreversible reaction (kb == 0, extremely common -- degradation,
    # dephosphorylation, ...) with more products than substrates in its
    # order gives ratio == 0 and a *negative* exponent here -- 0 raised to
    # a negative power is undefined (Python raises ZeroDivisionError, not
    # just returns inf), and physically Kd really would be infinite (the
    # reaction never runs backward even a little), so there's no finite
    # value to report.
    if ratio == 0 and exponent < 0:
        return None
    return ratio ** exponent


def describe_reac(path):
    r = moose.element(path)
    sub_order, prd_order = _reac_orders(r)
    # Raw MOOSE-native Kf/Kb (mM-based, order-dependent -- see
    # _conc_scale's own comment for the exact dimensional convention) and
    # numKf/numKb (number-based, never concentration-dependent) -- all
    # unconverted. subOrder/prdOrder are included specifically so the
    # frontend's own unit-conversion module can apply the same order-
    # dependent rate-constant scaling _conc_scale used to apply here,
    # against whatever concentration/time unit the Units menu currently
    # has selected, instead of this backend baking in one fixed choice.
    kd = _kd_value(sub_order, prd_order, r.Kf, r.Kb)
    kd_label = "Keq" if sub_order == prd_order else "Kd"

    tau = 1.0 / (r.numKf + r.numKb) if (r.numKf + r.numKb) > 0 else None

    return _node(r, "reac", {
        "Kf": r.Kf, "Kb": r.Kb,
        "subOrder": sub_order, "prdOrder": prd_order,
        "numKf": r.numKf, "numKb": r.numKb,
        "kd": kd, "kdLabel": kd_label,
        "tau": tau,
    })


def rescale_reac_for_order_change(elem, old_sub_order, old_prd_order, changed_side):
    """Called right after a substrate/product edge add or remove has
    changed a Reac's order (see server.py's add_edge/remove_edge) -- holds
    the reaction's Kd/Keq fixed at whatever it was just before the edge
    changed, by rescaling *only* the side whose order actually changed
    (changed_side: "sub" or "prd"); the other side's raw Kf/Kb is left
    untouched. Without this, MOOSE keeps the same raw number in the
    changed field and silently reinterprets it under the new order's
    different units (Reac.Kf's units depend on order -- see
    _rate_unit_label) -- a wildly wrong jump in the reaction's actual
    kinetics, not just a display issue. A no-op if there isn't a
    meaningful Kd yet (see _kd_value) or the rescale hits a degenerate
    power (e.g. a zero Kd raised to a negative exponent).
    """
    kf_old = elem.Kf / _conc_scale(old_sub_order)
    kb_old = elem.Kb / _conc_scale(old_prd_order)
    kd = _kd_value(old_sub_order, old_prd_order, kf_old, kb_old)
    if kd is None:
        return
    new_sub_order, new_prd_order = _reac_orders(elem)
    try:
        if changed_side == "sub":
            if new_sub_order == new_prd_order:
                kf_new = kd * kb_old
            else:
                kf_new = kb_old / (kd ** (new_sub_order - new_prd_order))
            elem.Kf = kf_new * _conc_scale(new_sub_order)
        else:
            if new_sub_order == new_prd_order:
                kb_new = kf_old / kd if kd != 0 else None
            else:
                kb_new = kf_old * (kd ** (new_sub_order - new_prd_order))
            if kb_new is not None:
                elem.Kb = kb_new * _conc_scale(new_prd_order)
    except (ZeroDivisionError, OverflowError, ValueError):
        pass


def describe_enz(path):
    e = moose.element(path)
    is_mm = "MMenz" in e.className
    # Native MOOSE units (mM for Km) -- unconverted, same reasoning as
    # describe_pool's own conc/concInit.
    km_display = e.Km
    extra = {
        "mechanism": "michaelis-menten" if is_mm else "explicit-complex",
        # The parent molecule this enzyme is attached to (like a
        # ConcChan's own parentPoolId above) -- this element's own MOOSE
        # parent, not a message neighbor. Distinct from "parentId" (set
        # later, in build_graph's own loop) which instead walks up to the
        # nearest enclosing group/compartment for canvas containment.
        "parentPoolId": e.parent.path,
    }
    if is_mm:
        extra.update({"Km": km_display, "kcat": e.kcat})
    else:
        # k1/k2 are MOOSE's own "number units" rate constants (Enz.cpp:
        # "v is in number units") -- labeled numK1/numK2 here (mirroring
        # how numKf/numKb are already labeled for Reac) so they're never
        # confused with concK1, the concentration-based counterpart k1
        # converts to/from internally via the mesh's volume (see
        # Enz::setK1/getK1). k2 has no such counterpart -- it's already a
        # plain unimolecular rate with no concentration term either way
        # (Enz::setK2/getK2 just store/return k2_ directly) -- so there's
        # nothing to add a second field for there. k3 is *literally* the
        # same field as kcat: Enz.cpp's own Finfo for "k3" registers
        # Enz::setKcat/getKcat directly as its setter/getter. Editing kcat
        # (Enz::vSetKcat) rescales k2 to preserve ratio and recomputes
        # concK1/k1 to preserve Km; editing Km (Enz::vSetKm) leaves k2/kcat
        # (hence ratio) untouched and recomputes only concK1/k1 -- both
        # exactly the "change one thing, MOOSE preserves the rest" rule the
        # UI relies on, so k3 itself is never shown as a separate field.
        extra.update({
            "k1": e.k1, "k1Label": "numK1",
            "k2": e.k2, "k2Label": "numK2",
            "concK1": e.concK1, "concK1Label": "K1",
            "Km": km_display, "kcat": e.kcat, "ratio": e.ratio,
        })
    return _node(e, "enz", extra)


def describe_concchan(path):
    c = moose.element(path)
    in_pools = c.neighbors["in"]
    out_pools = c.neighbors["out"]
    return _node(c, "concchan", {
        "permeability": c.permeability,
        "numChan": c.numChan,
        "flux": c.flux,
        # The parent pool (like an enzyme's substrate) is structural --
        # it's this element's own MOOSE parent, not a message neighbor.
        "parentPoolId": c.parent.path,
        # .neighbors[...] returns bare Ids, not ObjIds -- Id.path omits
        # the array-index suffix every live element's own .path otherwise
        # always carries (e.g. ".../CaM_gr[0]/CaM_Ca4" instead of
        # ".../CaM_gr[0]/CaM_Ca4[0]"), so a frontend id lookup against
        # this value never matches the real node id build_graph gives
        # that same pool elsewhere -- re-wrapped through moose.element()
        # here (same fix as every add_edge call below) to get the
        # properly-indexed path back.
        "inPoolId": moose.element(in_pools[0]).path if in_pools else None,
        "outPoolId": moose.element(out_pools[0]).path if out_pools else None,
    })


# moose's own live Avogadro constant (basecode/Constants.h), not a
# hardcoded literal -- a stale copy here previously drifted from the
# actual compiled-in value (confirmed directly: 6.0221415e23 vs the real
# 6.02214076e23), which matters for more than numeric drift: the SBML
# reader installs a kkit-authored Function's expr using this exact same
# constant's own repr() text (see reader.py's _KkitInputs), so any
# mismatch here would also break clean_func_expr's purely syntactic
# pattern-match against a reloaded model, not just introduce a tiny
# rounding error.
_FUNC_NA = moose.NA
_FUNC_XVAR_RE = re.compile(r"\bx(\d+)\b")


def _func_expr_scale(func):
    """NA * (target pool's volume) -- the exact multiplicative factor
    moose's own Stoich::zombifyPoolFuncWithScaling applies (verified
    directly against moose-core's ksolve/Stoich.cpp/FuncTerm.cpp) to a
    Function's output once its valueOut drives a pool's conc/concInit.
    FuncTerm::operator() always evaluates x0, x1, ... against the pool's
    raw molecule count N -- Pool has no concOut broadcast field to push
    concentration with at all, only nOut (see add_edge's own funcInput
    comment) -- then multiplies the WHOLE expression's result by this same
    scale once, at the very end, before writing it back as the target's
    own N. For a pure function of t (no x-tokens at all, a genuine
    Stimulus), that final multiply exactly cancels back out and needs no
    correction. For anything that actually references a pool input, it
    doesn't: a raw N value substituted straight into an expression
    authored in concentration terms is exactly `scale` times too large,
    and unlike the missing correction, one multiply applied to the whole
    result can't retroactively fix that term-by-term for anything but a
    purely linear-homogeneous expression (a summation) -- verified
    directly (a "sum" pool coming back 1000x-plus too large, a "general"
    x0*x1+2 not landing anywhere near the intended small constant).
    Returns None if the function isn't actually driving a target pool yet
    (nothing to scale against), or if it's wired to setN/setNInit rather
    than setConc/setConcInit -- verified directly (a Function driving setN
    with a plain, unscaled "x0*2" landed exactly on 2*(source pool's own
    n), no correction needed or applied) that an n-domain target's own x0,
    x1, ... are already the connected pools' raw N -- exactly what
    FuncTerm::operator() evaluates against regardless of dest field -- so
    there's nothing for this correction to undo in that case; it only
    exists to convert that same raw-N evaluation back into the
    concentration-domain terms a conc/concInit target's expr is authored
    in."""
    target_id, dest_field = _stim_field(func)
    if target_id is None or dest_field not in ("setConc", "setConcInit"):
        return None
    return _FUNC_NA * moose.element(target_id).volume


def _scale_func_expr(expr, scale):
    """Rewrites every x0, x1, ... reference in a clean, user/auto-authored
    expr (concentration-domain, e.g. "x0*x1+2") into the form that must
    actually be installed on the live moose Function ("(x0/scale)*
    (x1/scale)+2") to make Stoich's own single end-of-expression volScale
    multiply (see _func_expr_scale) land on the right answer. A no-op for
    an expr with no x-tokens at all (a genuine Stimulus's pure function
    of t) or when `scale` is None."""
    if scale is None:
        return expr
    return _FUNC_XVAR_RE.sub(lambda m: f"(x{m.group(1)}/{scale!r})", expr)


def _unscale_func_expr(expr, scale):
    """Reverses _scale_func_expr exactly, back to the clean, user-facing
    form -- for display (describe_stim) and for save/reload
    (_snapshot_stims's own SBML annotation), neither of which should ever
    show the internal scaled form. Relies on _scale_func_expr's fixed,
    deterministic substitution pattern -- and repr() of the same target
    pool's volume always formatting identically -- to match exactly; not
    a general algebraic simplifier."""
    if scale is None:
        return expr
    pattern = re.compile(r"\(x(\d+)/" + re.escape(repr(scale)) + r"\)")
    return pattern.sub(lambda m: f"x{m.group(1)}", expr)


def set_func_expr(func, raw_expr):
    """The single place every write path (create_stim/create_sumfunc/
    create_genfunc/add_edge/remove_edge/_restore_stims/update_stim) should
    go through to set a Function's own expr, so the concentration-domain
    scaling correction (see _func_expr_scale) is never applied
    inconsistently or forgotten. Requires the Function's valueOut to
    already be connected to its target pool (_stim_field needs to resolve
    it) -- callers that build a brand new Function connect that message
    first."""
    func.expr = _scale_func_expr(raw_expr, _func_expr_scale(func))


def clean_func_expr(func):
    """The inverse counterpart of set_func_expr -- what every read path
    (describe_stim, _snapshot_stims) should call instead of reading
    func.expr directly, to get back the clean, user-facing expr rather
    than the internally-scaled form actually installed on the live
    object."""
    return _unscale_func_expr(func.expr, _func_expr_scale(func))


def _stim_field(func):
    """Which pool field (setConc/setConcInit) a Stimulus Function's
    valueOut is wired to -- read back from the live message itself (not
    re-derived from the target's current isBuffered state), so a stimulus
    keeps behaving the way it was actually built even if the target pool's
    buffered flag is changed afterward.

    Deliberately reached from the TARGET's own msgIn, not func's own
    msgOut -- verified directly against a real legacy .g file (a
    SUMTOTAL-derived Function, Vinu_23Sep_with_gr.g's own tot_CaM_CaMKII)
    that iterating func.msgOut segfaults the whole process: one of its
    cached entries is a corrupted ObjId (a MOOSE/pybind11-level dangling
    reference, most likely a stale cache left behind by however ReadKkit
    assembles a SUMTOTAL Function's own messages) where even repr() or
    reading a single field crashes, not just moose.element() -- no
    Python-level try/except can catch that, since it's a native
    segmentation fault, not a catchable exception. func.neighbors
    (MOOSE's own higher-level, already-resolved neighbor lookup -- the
    same API _function_inputs already relies on) never touched the
    broken entry and reliably finds the real target; crossing over to
    the TARGET's own msgIn from there (a completely separate cache)
    avoids the corrupted entry entirely and was confirmed safe against
    the same file."""
    targets = func.neighbors["valueOut"]
    if not targets:
        return None, None
    target = moose.element(targets[0])
    for m in target.msgIn:
        msg = moose.element(m)
        if moose.element(msg.e1).path != func.path:
            continue
        if "valueOut" in msg.srcFieldsOnE1:
            dest = msg.destFieldsOnE2[0] if msg.destFieldsOnE2 else None
            return target.path, dest
    return target.path, None


def _function_inputs(f):
    """The PATHS of the molecules feeding x0, x1, ... into a Function's
    own expr, in that exact order. A Function's "x" child is a single
    Variable element holding its whole input vector -- NOT a vec of
    numVars separate elements (verified directly: indexing it by data-
    index, x[0]/x[1]/..., just aliases back to the same one element every
    time) -- so each input pool is read back off a single *repeated*
    "input" destField instead, in MESSAGE order. Relying on message order
    for "which slot is which" is the same assumption this app already
    makes elsewhere for the identical reason (model_tools.py's own
    _equation_side, reading a reaction's substrate/product neighbors
    left-to-right) -- verified directly against a legacy .g SUMTOTAL-
    derived Function (synSynth7.g's own tot_CaM_CaMKII): the two addmsg
    lines defining it appear in the file in the same order
    neighbors['input'] returns them.

    A Function built with zero inputs (a pure constant/time expression)
    has no "x" child at all -- moose.element would create a bogus new one
    if asked for a path that doesn't exist, so numVars == 0 is checked
    first rather than trying and catching."""
    if f.numVars == 0:
        return []
    x = moose.element(f.path + "/x")
    return [moose.element(n).path for n in x.neighbors["input"]]


def _is_plain_sum_expr(expr, num_vars):
    """True if expr is EXACTLY 'x0+x1+...+x(num_vars-1)' -- the only shape
    add_edge's own funcInput handling, or a legacy .g SUMTOTAL, ever
    produces for a summation function. This is the sole remaining way to
    recognize one at all: moose's own allowUnknownVariable flag can no
    longer be set to False by anyone -- verified directly,
    Function::setAllowUnknownVariable is now a silent no-op in the
    currently installed moose build, always reading back True regardless
    of what's assigned, for a .g-loaded SUMTOTAL exactly as much as an
    SBML-reconstructed one (moose.loadModel's own ReadKkit::buildSumTotal
    hits the identical no-op)."""
    if num_vars == 0:
        return False
    return expr.replace(' ', '') == '+'.join(f'x{i}' for i in range(num_vars))


def describe_stim(path):
    """A Function is one of three things, by its own numVars and expr (no
    separate stored flag -- this is deliberately reload-robust, since it's
    re-derived fresh from live moose state every time, regardless of
    whether the model came from a .g file, an SBML round-trip, or was built
    interactively this session):
    - expr is exactly "x0+x1+...+x(numVars-1)": a summation function --
      ReadKkit.cpp's own buildSumTotal produces this shape for a legacy .g
      SUMTOTAL, and create_sumfunc does the same for one built
      interactively here (add_edge's own funcInput handling never lets a
      summation function's expr become anything else). Type "func" (the
      Sigma icon; no user-editable expr). Checked FIRST and independently
      of numVars/input count otherwise mattering -- a freshly created,
      still zero-input summation function is unambiguously a "func" from
      the moment it's created, not indistinguishable from a genuine stim
      the way relying on "has it got any inputs yet" alone would leave it
      (see _is_plain_sum_expr's own num_vars==0 guard, though: zero inputs
      with an empty expr doesn't match the pattern above and falls through
      to "stim" below, same as before -- there's no "x0+...+x(-1)" shape to
      check against).
    - numVars==0 (and not a sum): a genuine stimulus, a pure constant/
      time-based driver with no pool inputs at all -- type "stim".
    - numVars>0 (and not a sum): a general function, user-authored,
      referencing its own x0, x1, ... inputs however it likes (and possibly
      other names too, unlike a summation function) -- type "genfunc" (the
      f(x) icon). Its own input count can no longer be declared ahead of
      wiring (see create_genfunc/update_stim's own matching comments), so
      numVars here always equals however many are actually wired, the
      same as a sum -- there's no "reserved but unwired slot" case left
      to distinguish.
    All three still drive a target pool the same way (_stim_field)."""
    f = moose.element(path)
    target_id, dest_field = _stim_field(f)
    input_ids = _function_inputs(f)
    expr = clean_func_expr(f)
    # The sum check uses len(input_ids), not f.numVars: numVars can only
    # grow, never shrink (moose-core deprecated setting it -- see
    # add_edge's own matching comment), so after a sum has had an input
    # removed, f.numVars can be stuck higher than its own actual,
    # currently-wired input count, which len(input_ids) always reflects
    # correctly regardless of that history.
    if _is_plain_sum_expr(expr, len(input_ids)):
        node_type = "func"
    elif f.numVars == 0:
        node_type = "stim"
    else:
        node_type = "genfunc"
    return _node(f, node_type, {
        "expr": expr,
        "targetId": target_id,
        # "conc" / "concInit" -- stripped of the "set" prefix moose's dest
        # field names carry, to match the plain field names used elsewhere
        # in this API (e.g. describe_pool's own "conc"/"concInit" keys).
        "field": dest_field[3].lower() + dest_field[4:] if dest_field else None,
        "inputIds": input_ids,
        # A general function's own "how many inputs it handles" is just
        # len(input_ids) now, the same as a sum -- declaring capacity
        # ahead of wiring is no longer supported at all (see this
        # function's own docstring note on "genfunc" above), so there's
        # no longer a case where f.numVars would differ from it.
        "numInputs": len(input_ids),
    })


def describe_group(path, collapsed=False):
    return _node(moose.element(path), "group", {"collapsed": collapsed})


def describe_compartment(path, collapsed=False):
    c = moose.element(path)
    return _node(c, "compartment", {
        "volume": c.volume, "diameter": volume_to_diameter(c.volume), "collapsed": collapsed,
    })


def build_graph(model_path, extra_plot_windows=None, extra_collapsed=None):
    """`extra_plot_windows` (optional {live pool path: window}) is merged
    in on top of whatever detect_existing_plots finds from a legacy .g
    file's own /graphs folders -- used by load_sbml to report back
    plotWindow assignments read from this app's own custom SBML annotation
    (see server.py's _extract_plot_windows_from_sbml), since SBML has no
    native equivalent of kkit's /graphs plot tables at all.

    `extra_collapsed` (optional {live group/compartment path: bool}) is the
    same idea for a group's collapsed/expanded display state -- purely a
    frontend rendering concern (see App.jsx), with no native SBML
    representation either, read back via server.py's own
    _extract_collapsed. Defaults to expanded (False) for anything not in
    the map, which covers every legacy .g file (no such concept there) and
    a freshly created group."""
    nodes = []
    # Keyed by (from, to, type) rather than appended one entry per
    # moose.connect -- a stoichiometry > 1 reaction (e.g. "2A -> B") is
    # represented in MOOSE as *multiple separate messages* between the same
    # reac and pool (verified directly: neighbors["sub"] lists the same pool
    # once per message), which would otherwise produce fully-overlapping,
    # visually indistinguishable duplicate edges. Counting them here instead
    # lets the frontend draw one line with a stoichiometry number on it.
    edge_counts = {}

    def add_edge(frm, to, typ):
        key = (frm, to, typ)
        edge_counts[key] = edge_counts.get(key, 0) + 1

    # Compartments and groups go into `nodes` before anything else, and
    # groups are depth-sorted among themselves, so every container precedes
    # its children -- React Flow requires a parent node to appear earlier in
    # the node array than any child referencing its id via parentId.
    extra_collapsed = extra_collapsed or {}
    compartments = [moose.element(c) for c in moose.wildcardFind(model_path + "/##[CLASS=CubeMesh]")]
    for compt in compartments:
        nodes.append(describe_compartment(compt.path, extra_collapsed.get(compt.path, False)))

    groups = []
    for compt in compartments:
        # Scoped to each compartment's own subtree, not the whole model --
        # a legacy .g file's loader also creates plain Neutral folders like
        # /graphs, /moregraphs, /geometry at the model root (verified
        # directly against group_epi.g), which aren't chemistry groups and
        # sit outside any compartment, so this naturally excludes them.
        for g in moose.wildcardFind(compt.path + "/##[CLASS=Neutral]"):
            groups.append(moose.element(g))
    groups.sort(key=lambda g: g.path.count("/"))
    for g in groups:
        nodes.append(describe_group(g.path, extra_collapsed.get(g.path, False)))

    plot_windows = detect_existing_plots(model_path)
    if extra_plot_windows:
        plot_windows.update(extra_plot_windows)
    for p in moose.wildcardFind(model_path + "/##[ISA=PoolBase]"):
        p = moose.element(p)
        nodes.append(describe_pool(p.path, plot_windows.get(p.path)))

    for r in moose.wildcardFind(model_path + "/##[ISA=Reac]"):
        r = moose.element(r)
        nodes.append(describe_reac(r.path))
        # .neighbors[...] returns bare Ids, not ObjIds -- Id.path omits
        # the array-index suffix every live element's own .path otherwise
        # always carries, so an edge built straight from it carries a
        # substrate/product endpoint id that never matches any real node
        # id build_graph gives that same pool elsewhere -- React Flow
        # silently drops any edge whose endpoint doesn't resolve, which is
        # exactly what read as "edges connecting Reac/Pool/Enz objects are
        # frequently missing" (verified directly: half of a real file's
        # own substrate/product/chan edges had this exact shape). Re-
        # wrapped through moose.element() here, and at every other
        # .neighbors[...]-sourced add_edge call below, to get the
        # properly-indexed path back.
        for sub in r.neighbors["sub"]:
            add_edge(moose.element(sub).path, r.path, "substrate")
        for prd in r.neighbors["prd"]:
            add_edge(r.path, moose.element(prd).path, "product")

    for e in moose.wildcardFind(model_path + "/##[ISA=EnzBase]"):
        e = moose.element(e)
        nodes.append(describe_enz(e.path))
        # Used to read this off e.neighbors["enz"] -- but that message
        # field doesn't exist at all on an MMenz (MOOSE prints a stderr
        # warning and silently returns [] every time, verified directly
        # against Kholodenko.g, an all-MMenz model: zero "enzyme" edges
        # came out of the old loop), and is unreliably wired even on a
        # real explicit-complex Enz in some loaded .g files (a handful of
        # synSynth7.g's own enzymes had no "enz" message either). The
        # enzyme's own MOOSE tree parent -- already the reliable signal
        # describe_enz's own parentPoolId uses above -- is always its real
        # host pool for both mechanisms, so it needs no neighbor lookup at
        # all.
        add_edge(e.parent.path, e.path, "enzyme")
        for sub in e.neighbors["sub"]:
            add_edge(moose.element(sub).path, e.path, "substrate")
        for prd in e.neighbors["prd"]:
            add_edge(e.path, moose.element(prd).path, "product")

    for c in moose.wildcardFind(model_path + "/##[ISA=ConcChan]"):
        c = moose.element(c)
        nodes.append(describe_concchan(c.path))
        add_edge(c.parent.path, c.path, "chanParent")
        for in_pool in c.neighbors["in"]:
            add_edge(moose.element(in_pool).path, c.path, "chanIn")
        for out_pool in c.neighbors["out"]:
            add_edge(c.path, moose.element(out_pool).path, "chanOut")

    for f in moose.wildcardFind(model_path + "/##[ISA=Function]"):
        f = moose.element(f)
        node = describe_stim(f.path)
        nodes.append(node)
        if node["targetId"]:
            add_edge(f.path, node["targetId"], "stimTarget")
        for input_id in node["inputIds"]:
            add_edge(input_id, f.path, "funcInput")

    for node in nodes:
        node["parentId"] = container_parent_id(node["id"], model_path)

    edges = [
        {"from": frm, "to": to, "type": typ, "stoich": count}
        for (frm, to, typ), count in edge_counts.items()
    ]
    return {"nodes": nodes, "edges": edges}
