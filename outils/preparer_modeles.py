"""Télécharge les modèles d'IA et les réduit au format .pack lu par src/travail.js.

    pip install onnx onnxruntime numpy && python3 outils/preparer_modeles.py

Les gros noyaux sont stockés en 8 bits avec une échelle par canal, puis remis en flottants au chargement :
environ quatre fois moins lourd, pour un écart moyen d'un niveau de couleur sur 255 (LaMa).
"""
import json, os, tempfile, urllib.request
import numpy as np, onnx, onnxruntime as o
from onnx import numpy_helper as nh

HF = 'https://huggingface.co/'
SOURCES = {
  'lama': HF + 'Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx',  # Apache-2.0
  'migan': HF + 'andraniksargsyan/migan/resolve/main/migan.onnx',  # MIT
  'sam_enc': HF + 'Xenova/slimsam-77-uniform/resolve/main/onnx/vision_encoder.onnx',  # Apache-2.0
  'sam_dec': HF + 'Xenova/slimsam-77-uniform/resolve/main/onnx/prompt_encoder_mask_decoder.onnx',
}
SORTIE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'modeles')
os.makedirs(SORTIE, exist_ok=True)
TMP = tempfile.mkdtemp()

def telecharger(m):
  f = os.path.join(TMP, m + '.onnx')
  urllib.request.urlretrieve(SOURCES[m], f)
  return f

# Dimensions figées : le graphe se simplifie et tourne mieux sur la carte graphique.
SH={'lama':{'image':[1,3,512,512],'mask':[1,1,512,512]},'migan':{'image':[1,3,512,512],'mask':[1,1,512,512]},
'sam_enc':{'pixel_values':[1,3,1024,1024]},'sam_dec':{'input_points':[1,1,None,2],'input_labels':[1,1,None],'image_embeddings':[1,256,64,64],'image_positional_embeddings':[1,256,64,64]}}
for m,sh in SH.items():
  M=onnx.load(telecharger(m))
  del M.graph.value_info[:]
  for i in M.graph.input:
    if i.name in sh:
      for d,v in zip(i.type.tensor_type.shape.dim,sh[i.name]):
        if v: d.ClearField('dim_param'); d.dim_value=v
  onnx.save(M,TMP+'/x.onnx')
  so=o.SessionOptions(); so.graph_optimization_level=o.GraphOptimizationLevel.ORT_ENABLE_BASIC; so.optimized_model_filepath=TMP+'/y.onnx'
  so.log_severity_level=3
  o.InferenceSession(TMP+'/x.onnx',so,providers=['CPUExecutionProvider'])
  M=onnx.load(TMP+'/y.onnx'); g=M.graph
  seen={};tens=[];blob=bytearray();raw=0;off=0;ren={}
  keep=[]
  for t in g.initializer:
    a=nh.to_array(t)
    if a.dtype!=np.float32 or a.size<256: keep.append(t); continue
    h=(a.shape,a.tobytes())
    if h in seen: ren[t.name]=seen[h]; continue
    seen[h]=t.name
    r=a.reshape(a.shape[0],-1) if a.shape[0]>1 and a.ndim>1 else a.reshape(-1,256) if a.size%256==0 else a.reshape(1,-1)
    s=np.abs(r).max(1)/127; s[s==0]=1
    q=np.round(r/s[:,None]).astype(np.int8); err=np.sqrt(((q*s[:,None]-r)**2).mean()/(r**2).mean())
    # Seuls les gros noyaux passent en 8 bits : les tables de Fourier et les petits tenseurs y sont trop sensibles.
    mode='q8' if a.size>20000 and err>0 and ('filter_const' not in t.name) else 'f32'
    if m=='migan' and a.shape==(512,512): mode='q8'
    e=dict(n=a.size,r=r.shape[0],m=mode,o=len(blob))
    blob+= (a.tobytes() if mode=='f32' else s.astype('<f4').tobytes()+q.tobytes())
    while len(blob)%4: blob.append(0)
    tens.append(e)
    n=onnx.TensorProto(); n.name=t.name; n.data_type=1; n.dims.extend(t.dims); n.data_location=1
    for k,v in dict(location='w.bin',offset=str(off),length=str(a.nbytes)).items():
      x=n.external_data.add(); x.key=k; x.value=v
    off+=a.nbytes; keep.append(n)
  del g.initializer[:]; g.initializer.extend(keep)
  for n in g.node:
    for i,x in enumerate(n.input):
      if x in ren: n.input[i]=ren[x]
  gb=M.SerializeToString(); hd=json.dumps(dict(graphe=len(gb),total=off,t=tens),separators=(',',':')).encode()
  hd+=b' '*((-(len(hd)+4))%4); gb+=b''; pad=(-len(gb))%4
  out=len(hd).to_bytes(4,'little')+hd+gb+b'\0'*pad+bytes(blob)
  open(os.path.join(SORTIE,f'{m}.pack'),'wb').write(out)
  print(f'{m}.pack', round(len(out)/1e6,1), 'Mo')
