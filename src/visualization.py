"""Gera uma figura de inspeção do dataset."""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def save_example(image, target, class_name, output_path: str | Path) -> None:
    image = image.permute(1, 2, 0).numpy()
    masks = target["masks"].numpy()
    binary = masks.any(axis=0) if len(masks) else np.zeros(image.shape[:2], dtype=bool)
    figure, axes = plt.subplots(1, 4, figsize=(16, 4))
    axes[0].imshow(image); axes[0].set_title(f"Imagem ({class_name})")
    axes[1].imshow(binary, cmap="gray"); axes[1].set_title("Mascara")
    axes[2].imshow(binary, cmap="gray"); axes[2].set_title("Mascara binaria")
    axes[3].imshow(image)
    for box in target["boxes"].numpy():
        x1, y1, x2, y2 = box
        axes[3].plot([x1, x2, x2, x1, x1], [y1, y1, y2, y2, y1], "r-")
    axes[3].set_title(f"Bounding box: {class_name}")
    for axis in axes:
        axis.axis("off")
    figure.tight_layout()
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output_path, dpi=150)
    plt.close(figure)
