"""Safe XML parsing and clean-room structural validators for deposition files.

Rejects DTD and entity declarations before invoking ``xml.etree.ElementTree``
so external inputs cannot trigger XML entity expansion or external-entity
lookups, without requiring optional third-party XML packages.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

_FORBIDDEN_XML_DECL_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)

_VALID_LPR_THICKNESS_CONTROLS = frozenset({"OMS", "RATE", "QUARTZ", "ROUNDS", "WB_OMS"})
_VALID_LPR_TRIGGER_FKT = frozenset(
    {"FORWARD", "BACKWARD", "OFFSET", "FORWARD_2", "BACKWARD_2", "ABSOLUTE", "ADMITTANCE"}
)
_VALID_TPR_CONTROLS = frozenset({"Monochromatic", "Spectral", "Merit", "Rate", "Rounds", "Crystal"})
_VALID_TPR_STEP_TYPES = frozenset({"Deposition", "Etching"})
_VALID_TPR_CAL_MODES = frozenset({"None", "Single", "Multi"})
_VALID_DISPERSION_ROLES = frozenset({"Layer", "Substrate"})

DEFAULT_MAX_XML_BYTES = 20_000_000


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def safe_parse_xml(xml_text: str | bytes, *, max_bytes: int = DEFAULT_MAX_XML_BYTES) -> ET.Element:
    """Parse an XML document safely after rejecting DTD/entity declarations and oversized inputs."""
    if isinstance(xml_text, str):
        raw = xml_text.encode("utf-8")
    elif isinstance(xml_text, (bytes, bytearray)):
        raw = bytes(xml_text)
    else:
        raise TypeError(f"xml_text must be str or bytes, got {type(xml_text).__name__}")

    if len(raw) > max_bytes:
        raise ValueError(f"XML payload exceeds maximum allowed size ({len(raw)} > {max_bytes} bytes)")

    if _FORBIDDEN_XML_DECL_RE.search(raw):
        raise ValueError("XML payload rejected: DOCTYPE and ENTITY declarations are not allowed")

    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed XML document: {exc}") from exc


def _require_attrs(el: ET.Element, attrs: tuple[str, ...], ctx: str) -> None:
    missing = [name for name in attrs if not el.attrib.get(name)]
    if missing:
        raise ValueError(f"{ctx}: missing required attribute(s): {', '.join(missing)}")


def _require_float_attr(el: ET.Element, attr: str, ctx: str, *, allow_missing: bool = False) -> float | None:
    val = el.attrib.get(attr)
    if val is None or val == "":
        if allow_missing:
            return None
        raise ValueError(f"{ctx}: missing required numeric attribute {attr!r}")
    try:
        parsed = float(val)
    except ValueError as exc:
        raise ValueError(f"{ctx}: attribute {attr!r} is not numeric: {val!r}") from exc
    return parsed


def _require_int_attr(el: ET.Element, attr: str, ctx: str, *, allow_missing: bool = False) -> int | None:
    val = el.attrib.get(attr)
    if val is None or val == "":
        if allow_missing:
            return None
        raise ValueError(f"{ctx}: missing required integer attribute {attr!r}")
    try:
        return int(val)
    except ValueError as exc:
        raise ValueError(f"{ctx}: attribute {attr!r} is not an integer: {val!r}") from exc


def _validate_lpr_dispersions(disp_root: ET.Element, ctx: str) -> set[str]:
    names: set[str] = set()
    for idx, disp_el in enumerate(disp_root.findall("dispersion"), start=1):
        d_ctx = f"{ctx}/dispersion[{idx}]"
        _require_attrs(disp_el, ("name", "type"), d_ctx)
        role = disp_el.attrib["type"]
        if role not in _VALID_DISPERSION_ROLES:
            raise ValueError(f"{d_ctx}: invalid type {role!r}")
        name = disp_el.attrib["name"]
        names.add(name)

        table_el = disp_el.find("complex_refractive_index_table")
        n_el = disp_el.find("refractive_index")
        if table_el is not None:
            rows = table_el.findall("row")
            if not rows:
                raise ValueError(f"{d_ctx}: empty <complex_refractive_index_table>")
            for r_idx, row in enumerate(rows, start=1):
                r_ctx = f"{d_ctx}/row[{r_idx}]"
                wl = _require_float_attr(row, "wavelength", r_ctx)
                _require_float_attr(row, "n", r_ctx)
                k_val = _require_float_attr(row, "k", r_ctx)
                if wl is not None and wl <= 0.0:
                    raise ValueError(f"{r_ctx}: wavelength must be > 0, got {wl}")
                if k_val is not None and k_val < 0.0:
                    raise ValueError(f"{r_ctx}: k must be >= 0, got {k_val}")
        elif n_el is not None:
            if not n_el.attrib.get("method"):
                raise ValueError(f"{d_ctx}/refractive_index: missing 'method' attribute")
        else:
            raise ValueError(f"{d_ctx}: missing <complex_refractive_index_table> or <refractive_index>")
    return names


def validate_lpr_structure(xml_text: str | bytes) -> None:
    """Clean-room structural validation of a ``.LPR`` deposition recipe."""
    root = safe_parse_xml(xml_text)
    if _strip_ns(root.tag) != "process":
        raise ValueError(f"LPR root element must be <process>, got <{root.tag}>")
    _require_attrs(root, ("name", "program", "version", "date"), "<process>")

    for child_name in ("design", "Reference", "Spectrum", "Processspreadsheet", "MachineConstant", "GlobalMachineErrors", "dispersionsdata"):
        if root.find(child_name) is None:
            raise ValueError(f"LPR missing required element <{child_name}>")

    design_el = root.find("design")
    assert design_el is not None
    if design_el.find("Angle") is None or design_el.find("match_angle") is None:
        raise ValueError("LPR <design> must contain <Angle> and <match_angle>")

    ref_el = root.find("Reference")
    assert ref_el is not None
    _require_attrs(ref_el, ("Substrate",), "<Reference>")

    disp_root = root.find("dispersionsdata")
    assert disp_root is not None
    disp_names = _validate_lpr_dispersions(disp_root, "dispersionsdata")

    sheet = root.find("Processspreadsheet")
    assert sheet is not None
    layers = sheet.findall("ProcessLayer")
    if not layers:
        raise ValueError("LPR <Processspreadsheet> must contain at least one <ProcessLayer>")

    seen_numbers: set[int] = set()
    for idx, pl in enumerate(layers, start=1):
        p_ctx = f"ProcessLayer[{idx}]"
        d_el = pl.find("Design")
        o_el = pl.find("OMSParameter")
        if d_el is None or o_el is None:
            raise ValueError(f"{p_ctx}: missing required <Design> or <OMSParameter>")
        _require_attrs(d_el, ("number", "material", "physical_thickness", "optical_thickness", "wavelength", "chip"), f"{p_ctx}/Design")
        num = _require_int_attr(d_el, "number", f"{p_ctx}/Design")
        assert num is not None
        if num in seen_numbers:
            raise ValueError(f"{p_ctx}/Design: duplicate layer number {num}")
        seen_numbers.add(num)
        d_nm = _require_float_attr(d_el, "physical_thickness", f"{p_ctx}/Design")
        wl = _require_float_attr(d_el, "wavelength", f"{p_ctx}/Design")
        if d_nm is not None and d_nm < 0.0:
            raise ValueError(f"{p_ctx}/Design: physical_thickness must be >= 0, got {d_nm}")
        if wl is not None and wl <= 0.0:
            raise ValueError(f"{p_ctx}/Design: wavelength must be > 0, got {wl}")
        mat_name = d_el.attrib["material"]
        if disp_names and mat_name not in disp_names:
            raise ValueError(f"{p_ctx}/Design: material {mat_name!r} missing from <dispersionsdata>")

        _require_attrs(o_el, ("ThicknessControl", "TriggerPointFkt", "Rate", "Rounds"), f"{p_ctx}/OMSParameter")
        ctrl = o_el.attrib["ThicknessControl"]
        if ctrl not in _VALID_LPR_THICKNESS_CONTROLS:
            raise ValueError(f"{p_ctx}/OMSParameter: invalid ThicknessControl {ctrl!r}")
        fkt = o_el.attrib["TriggerPointFkt"]
        if fkt not in _VALID_LPR_TRIGGER_FKT:
            raise ValueError(f"{p_ctx}/OMSParameter: invalid TriggerPointFkt {fkt!r}")
        rate = _require_float_attr(o_el, "Rate", f"{p_ctx}/OMSParameter")
        if rate is not None and rate <= 0.0:
            raise ValueError(f"{p_ctx}/OMSParameter: Rate must be > 0, got {rate}")
        rounds = _require_int_attr(o_el, "Rounds", f"{p_ctx}/OMSParameter")
        if rounds is not None and rounds < 0:
            raise ValueError(f"{p_ctx}/OMSParameter: Rounds must be >= 0, got {rounds}")

    mc_el = root.find("MachineConstant")
    assert mc_el is not None
    _require_attrs(mc_el, ("MeasurementConfig", "TGW", "SubstrateDriveSpeed"), "<MachineConstant>")
    _require_float_attr(mc_el, "SubstrateDriveSpeed", "<MachineConstant>")


def validate_tpr_structure(xml_text: str | bytes) -> None:
    """Clean-room structural validation of a ``.TPR`` process runsheet."""
    root = safe_parse_xml(xml_text)
    if _strip_ns(root.tag) != "Process":
        raise ValueError(f"TPR root element must be <Process>, got <{root.tag}>")
    _require_attrs(root, ("Name", "UUID", "TprVersion"), "<Process>")

    pd_el = root.find("ProcessDesign")
    if pd_el is None:
        raise ValueError("TPR missing required element <ProcessDesign>")
    cal_mode = pd_el.attrib.get("OMSCalibrationMode")
    if cal_mode is not None and cal_mode not in _VALID_TPR_CAL_MODES:
        raise ValueError(f"TPR <ProcessDesign>: invalid OMSCalibrationMode {cal_mode!r}")

    steps = pd_el.findall("ProcessStep")
    if not steps:
        raise ValueError("TPR <ProcessDesign> must contain at least one <ProcessStep>")

    seen_steps: set[int] = set()
    for idx, ps in enumerate(steps, start=1):
        s_ctx = f"ProcessStep[{idx}]"
        _require_attrs(ps, ("StepNo", "Type", "Control", "Unit1"), s_ctx)
        step_no = _require_int_attr(ps, "StepNo", s_ctx)
        assert step_no is not None
        if step_no in seen_steps:
            raise ValueError(f"{s_ctx}: duplicate StepNo {step_no}")
        seen_steps.add(step_no)
        step_type = ps.attrib["Type"]
        if step_type not in _VALID_TPR_STEP_TYPES:
            raise ValueError(f"{s_ctx}: invalid Type {step_type!r}")
        ctrl = ps.attrib["Control"]
        if ctrl not in _VALID_TPR_CONTROLS:
            raise ValueError(f"{s_ctx}: invalid Control {ctrl!r}")
        if step_type == "Deposition":
            dep = ps.find("DepositionStep")
            if dep is None:
                raise ValueError(f"{s_ctx}: Deposition step missing <DepositionStep>")
            _require_attrs(dep, ("Material", "PhysicalThickness", "Rate"), f"{s_ctx}/DepositionStep")
            d_nm = _require_float_attr(dep, "PhysicalThickness", f"{s_ctx}/DepositionStep")
            rate = _require_float_attr(dep, "Rate", f"{s_ctx}/DepositionStep")
            if d_nm is not None and d_nm < 0.0:
                raise ValueError(f"{s_ctx}/DepositionStep: PhysicalThickness must be >= 0, got {d_nm}")
            if rate is not None and rate <= 0.0:
                raise ValueError(f"{s_ctx}/DepositionStep: Rate must be > 0, got {rate}")

    dd_el = root.find("DispersionData")
    if dd_el is not None:
        for idx, d_el in enumerate(dd_el.findall("Dispersion"), start=1):
            d_ctx = f"DispersionData/Dispersion[{idx}]"
            _require_attrs(d_el, ("Name", "Type"), d_ctx)
            if d_el.find("DispersionTable") is None and d_el.find("RefractionFormula") is None:
                raise ValueError(f"{d_ctx}: missing <DispersionTable> or <RefractionFormula>")


def validate_lmr_structure(xml_text: str | bytes) -> None:
    """Clean-room structural validation of a ``.LMR`` monitoring report."""
    root = safe_parse_xml(xml_text)
    if _strip_ns(root.tag) != "monitoringreport":
        raise ValueError(f"LMR root element must be <monitoringreport>, got <{root.tag}>")
    _require_attrs(root, ("name", "program", "version", "date"), "<monitoringreport>")

    sheet = root.find("monitoringspreadsheet")
    if sheet is None:
        raise ValueError("LMR missing required element <monitoringspreadsheet>")
    layers = sheet.findall("layer")
    if not layers:
        raise ValueError("LMR <monitoringspreadsheet> must contain at least one <layer>")

    disp_names: set[str] = set()
    disp_root = root.find("dispersionsdata")
    if disp_root is not None:
        disp_names = _validate_lpr_dispersions(disp_root, "dispersionsdata")

    seen_numbers: set[int] = set()
    for idx, el in enumerate(layers, start=1):
        l_ctx = f"monitoringspreadsheet/layer[{idx}]"
        _require_attrs(el, ("number", "material", "wavelength", "physical_thickness"), l_ctx)
        num = _require_int_attr(el, "number", l_ctx)
        assert num is not None
        if num in seen_numbers:
            raise ValueError(f"{l_ctx}: duplicate layer number {num}")
        seen_numbers.add(num)
        wl = _require_float_attr(el, "wavelength", l_ctx)
        d_nm = _require_float_attr(el, "physical_thickness", l_ctx)
        if wl is not None and wl <= 0.0:
            raise ValueError(f"{l_ctx}: wavelength must be > 0, got {wl}")
        if d_nm is not None and d_nm < 0.0:
            raise ValueError(f"{l_ctx}: physical_thickness must be >= 0, got {d_nm}")
        mat_name = el.attrib["material"]
        if disp_names and mat_name not in disp_names:
            raise ValueError(f"{l_ctx}: material {mat_name!r} missing from <dispersionsdata>")
