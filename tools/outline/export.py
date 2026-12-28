"""Write A.pt and B.pt (train.py) as the ONNX files the scanner loads.

python export.py ../../models
"""

import sys
from pathlib import Path

import torch

target = Path(sys.argv[1])
sys.argv = ["train.py", "A", "0", "1"]
import train  # noqa: E402

for weights, network, shape, names, file in (
    ("A.pt", train.Locate, (1, 3, 144, 256), ["maps", "present"], "outline-far.onnx"),
    ("B.pt", train.Refine, (1, 3, 200, 144), ["corners", "sure"], "outline-close.onnx"),
):
    model = network()
    model.load_state_dict(torch.load(weights))
    model.eval()
    torch.onnx.export(
        model,
        torch.zeros(shape),
        str(target / file),
        input_names=["picture"],
        output_names=names,
        opset_version=13,
        dynamo=False,
    )
    print("Wrote", target / file)
