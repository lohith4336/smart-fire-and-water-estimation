"""Download fixed public training inputs, check hashes and cache features."""
import hashlib
import shutil
import sys
from pathlib import Path
from urllib.request import urlopen

import cv2
import onnx

from extract import extract
from features import HERE, backbone

DIGESTS = {
    'mobilenet.onnx': 'C0C3F76D93FA3FD6580652A45618618A220FCED18BABF65774ED169DE0432AD5',
    'weather.zip': 'F8C25A686EA8BEF5D8F640F864B3B31B811F371F3D37CF92CC58978E0F8E664E',
    'test0.parquet': '03D222A4BA8752AF9FDCF47979B89BED7E5B93E1E147D62D304AFFFDDA79A85B',
    'test1.parquet': '03920CC483D9216CCF6E820CBF9920AE37AA3B4696AAD4CB13495ADC456D9B4E',
    'test2.parquet': '0B5405D2E77ED3DCD78176ABB49F257BDA8628C5D8620D1CD8ADD9F0FE6973D2',
    'train0.parquet': 'E8807DA0A8463AF77C3D45390A548014F50DC9F49BD2B2A605D458D6AC9BAC03',
    'train2.parquet': 'F5CAFE962000587CEA1FC312F476FA43C74E6B0192A22B38018E9B337586ECCC',
    'train4.parquet': '15B799049CB5409A3B40E093BF27E6ADD6315A311089EDDDC6BF4668FA02B1CE',
    'train5.parquet': 'FF112EE42428C1C2426FAE83D7442946D60DCCCBD98218DEE1772B7125ACE49B',
    'train7.parquet': 'CC4037E490A05CDB299E7FD99F9DCBB72362752C3764112080D5BC0634567929',
    'train8.parquet': '9102A2D563FA20E7BBED1BF3000ADC08E53D6801113146E5E6567447E4E75401',
}


def source(name):
    if name == 'mobilenet.onnx':
        return ('https://media.githubusercontent.com/media/onnx/models/main/validated/vision/'
                'classification/mobilenet/model/mobilenetv2-12.onnx')
    if name == 'weather.zip':
        return 'https://codeload.github.com/PerceptiLabs/Weather-Analysis/zip/refs/heads/main'
    split, index = Path(name).stem[:-1], Path(name).stem[-1]
    count = 9 if split == 'train' else 3
    return ('https://huggingface.co/datasets/badsaarow/d-fire/resolve/main/data/'
            f'{split}-0000{index}-of-0000{count}.parquet')


def checked_source(path):
    download = not path.exists()
    candidate = path.with_suffix('.download') if download else path
    if download:
        print('Downloading', path.name, flush=True)
        with urlopen(source(path.name), timeout=120) as response, candidate.open('wb') as target:
            shutil.copyfileobj(response, target)
    with candidate.open('rb') as file:
        if hashlib.file_digest(file, 'sha256').hexdigest().upper() != DIGESTS[path.name]:
            raise ValueError(f'Source changed or incomplete. Check {candidate}.')
    if download:
        candidate.replace(path)


def prepare(cache):
    cache.mkdir(exist_ok=True, parents=True)
    original = cache / 'mobilenet.onnx'
    checked_source(original)
    graph = HERE / 'mobilenet-v2.onnx'
    if not graph.exists():
        onnx.utils.extract_model(str(original), str(graph), ['input'], ['463'])
    cv2.setNumThreads(3)
    net = backbone()
    for name in DIGESTS:
        if name != original.name:
            checked_source(cache / name)
            extract(cache / name, net, 0.42)


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
