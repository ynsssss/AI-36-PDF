import copy
import hashlib
from PIL import Image
from ai36_pdf.plan_verification import verify_plan_crop


def test_crop_record_reproduces_exact_source_pixels(tmp_path):
    source=tmp_path/'source.pdf';source.write_bytes(b'explicit synthetic source identity')
    render=tmp_path/'render.png';Image.new('RGB',(100,100),'white').save(render)
    crop=tmp_path/'crop.png';Image.open(render).crop((10,10,80,80)).save(crop)
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    doc={'document':{'path':str(source),'sha256':sha(source)}}
    page={'render':{'path':str(render)}}
    record={'crop_path':str(crop),'crop_sha256':sha(crop),'render_sha256':sha(render),
            'crop_bbox_px':[10,10,80,80],'evidence':[{'bbox_px':[20,20,30,30]}]}
    assert verify_plan_crop(doc,page,record)
    for key,value in [('crop_sha256','0'*64),('render_sha256','0'*64),('crop_bbox_px',[0,0,70,70])]:
        bad=copy.deepcopy(record);bad[key]=value
        if key=='crop_bbox_px':
            # White pixels alone cannot prove position; evidence must be inside the crop.
            bad['evidence']=[{'bbox_px':[75,75,79,79]}]
        assert not verify_plan_crop(doc,page,bad)
    Image.new('RGB',(70,70),'black').save(crop)
    record['crop_sha256']=sha(crop)
    assert not verify_plan_crop(doc,page,record)
