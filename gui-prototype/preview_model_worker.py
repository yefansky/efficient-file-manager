"""Isolated, bounded VTK rasterization worker; stdout contains only PNG."""
import os
import sys
from pathlib import Path


def main(path):
    import vtk
    vtk.vtkObject.GlobalWarningDisplayOff()
    source = Path(path)
    if source.suffix.casefold() == '.obj':
        reader = vtk.vtkOBJReader()
    elif source.suffix.casefold() == '.gltf':
        reader = vtk.vtkGLTFReader()
    else:
        raise ValueError('unsupported model')
    reader.SetFileName(str(source)); reader.Update()
    data = reader.GetOutputDataObject(0)
    if data is None: raise ValueError('empty model')
    if data.IsA('vtkCompositeDataSet'):
        geometry = vtk.vtkCompositeDataGeometryFilter()
    else:
        geometry = vtk.vtkGeometryFilter()
    geometry.SetInputDataObject(data); geometry.Update()
    mesh = geometry.GetOutput()
    if mesh is None or mesh.GetNumberOfPoints() == 0: raise ValueError('no geometry')
    if mesh.GetNumberOfPoints() > 3_000_000 or mesh.GetNumberOfCells() > 4_000_000:
        raise ValueError('model too complex')
    mapper = vtk.vtkPolyDataMapper(); mapper.SetInputData(mesh); mapper.ScalarVisibilityOff()
    actor = vtk.vtkActor(); actor.SetMapper(mapper); actor.GetProperty().SetColor(.53, .73, .67)
    actor.GetProperty().SetInterpolationToPhong()
    renderer = vtk.vtkRenderer(); renderer.SetBackground(.07, .12, .14); renderer.AddActor(actor)
    renderer.ResetCamera(); camera = renderer.GetActiveCamera(); camera.Azimuth(35); camera.Elevation(22)
    renderer.ResetCameraClippingRange()
    window = vtk.vtkRenderWindow(); window.SetOffScreenRendering(1); window.SetSize(800, 520)
    window.SetMultiSamples(0); window.AddRenderer(renderer); window.Render()
    capture = vtk.vtkWindowToImageFilter(); capture.SetInput(window); capture.Update()
    writer = vtk.vtkPNGWriter(); writer.SetInputConnection(capture.GetOutputPort()); writer.WriteToMemoryOn(); writer.Write()
    data = writer.GetResult()
    if data is None: raise ValueError('no image')
    sys.stdout.buffer.write(bytes(memoryview(data))); sys.stdout.buffer.flush()
    window.Finalize()


if __name__ == '__main__':
    # The parent assigns restrictive Windows Job limits before this handshake;
    # never parse a user-supplied model before it has done so.
    if sys.stdin.buffer.read(1) != b'1': sys.exit(3)
    try: main(sys.argv[1])
    except Exception: sys.exit(2)
