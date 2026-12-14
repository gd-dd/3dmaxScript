"""Load the exact ZIP through the real shelf workspace without installation."""
import sys,json,hashlib,tempfile,zipfile,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent/'LXTools'/'src'))
from PySide6.QtWidgets import QApplication
from repository_panels import RepositoryWorkspace
app=QApplication([])
with tempfile.TemporaryDirectory(prefix='lx-rig-package-') as temp:
    base=Path(temp);root=base/'package'
    with zipfile.ZipFile(ROOT/'dist/LXTool-package.zip') as z:z.extractall(root)
    manifest=json.loads((root/'.lxtool/manifest.json').read_text('utf-8-sig'))
    assert set(p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file())==set(manifest['files'])|{'.lxtool/manifest.json'}
    for path,digest in manifest['files'].items():assert hashlib.sha256((root/path).read_bytes()).hexdigest()==digest,path
    tool=dict(manifest,root=root,id='repo-1342543761',panelData=json.loads((root/'.lxtool/panel.json').read_text('utf-8')))
    for key in ('APPDATA', 'LOCALAPPDATA', 'USERPROFILE'):
        (base/key).mkdir()
        os.environ[key] = str(base/key)
    workspace=RepositoryWorkspace(base/'tools',base/'config')
    for _ in range(2):
        try:
            workspace.display(tool)
            panel=workspace.native_panel.widget
            assert not hasattr(panel,'rig')
            assert set(panel.buttons)=={'rig-workbench','ribbon','retarget','animation-bake','keyframe-formula','material-split','parent-keep-world','pmx-import','root-cleanup','uv-overlap','drag-weights'}
            assert (root/'LX_DragWeights.ms').is_file()
            assert (root/'LX_RigSkin.ms').is_file()
            assert (root/'rig/max_ui.py').is_file()
            # The shelf factory requests hello on opening. Bare constructors stay idle.
            assert panel.process.state().value != 0
            assert 'hello' in panel.requests.values()
        finally:
            workspace.shutdown()
        assert panel.process.state().value==0
    workspace.shutdown()
print('PASS: exact ZIP hashes, 11 shelf entries, provider lifecycle, repeated open and shutdown')
