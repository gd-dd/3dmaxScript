"""Max host regression. Call on the active viewport after opening Drag Weights."""
from pymxs import runtime as rt


def check_projection(points):
    """Use the SDK, independent of MAXScript and Qt UI scaling, as the reference."""
    from drag_weights.handle import intersection, screen
    from drag_weights.skin import vec

    sdk = rt.dotNetClass('Autodesk.Max.GlobalInterface').Instance
    gw = sdk.COREInterface.ActiveViewExp.GW
    rt.gw.setTransform(rt.matrix3(1))
    normal = vec(rt.inverse(rt.getViewTM()).row3)
    samples = []
    for point in points:
        native = sdk.IPoint3NS.Create(0, 0, 0)
        gw.WTransPoint(sdk.Point3.Create(*point), native)
        expected = native.X, native.Y
        actual = screen(point)
        assert actual == expected, (point, actual, expected)
        # A ray cast from the handle must land on the same pixel, allowing
        # for integer truncation at the graphics window boundary.
        back = screen(intersection(actual, point, normal))
        assert max(abs(x-y) for x, y in zip(actual, back)) <= 1, (actual, back)
        samples.append(dict(native=expected, handle=actual, back=back))
    return samples
