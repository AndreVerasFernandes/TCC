"""Dataset TorchVision para imagens com mascaras JPEG correspondentes."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image
import torch
from torch.utils.data import Dataset

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp"}


@dataclass(frozen=True)
class ImageMaskPair:
    image: Path
    mask: Path
    class_name: str


def find_image_mask_pairs(root: str | Path) -> Tuple[List[ImageMaskPair], List[str]]:
    """Encontra pares e falhas de pareamento sem ignorar arquivos silenciosamente."""
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"Diretorio do dataset nao encontrado: {root}")

    pairs: List[ImageMaskPair] = []
    errors: List[str] = []
    for class_dir in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        files = {p.stem: p for p in class_dir.iterdir() if p.suffix.lower() in IMAGE_EXTENSIONS}
        for image_path in sorted(p for p in files.values() if not p.stem.endswith("_")):
            mask_path = files.get(image_path.stem + "_")
            if mask_path is None:
                errors.append(f"Mascara ausente para {image_path}")
                continue
            with Image.open(image_path) as image, Image.open(mask_path) as mask:
                if image.size != mask.size:
                    errors.append(f"Tamanhos diferentes: {image_path} {image.size} != {mask_path} {mask.size}")
            pairs.append(ImageMaskPair(image_path, mask_path, class_dir.name))
        for mask_path in sorted(p for p in files.values() if p.stem.endswith("_")):
            if mask_path.stem[:-1] not in files:
                errors.append(f"Imagem ausente para {mask_path}")

    return pairs, errors


def validate_dataset(root: str | Path, expected_classes: int = 20) -> Tuple[List[ImageMaskPair], List[str]]:
    pairs, errors = find_image_mask_pairs(root)
    class_names = sorted({pair.class_name for pair in pairs})
    if len(class_names) != expected_classes:
        errors.append(f"Esperadas {expected_classes} classes, encontradas {len(class_names)}")
    if errors:
        preview = "\n".join(errors[:20])
        suffix = "\n..." if len(errors) > 20 else ""
        raise ValueError(f"Validacao do dataset falhou ({len(errors)} problema(s)):\n{preview}{suffix}")
    return pairs, class_names


class BrazilianFoodDataset(Dataset):
    """Retorna uma imagem e targets no formato esperado pelo Mask R-CNN."""

    def __init__(self, pairs: Sequence[ImageMaskPair], class_names: Sequence[str], transform: Optional[Callable] = None) -> None:
        self.pairs = list(pairs)
        self.class_names = list(class_names)
        self.class_to_id: Dict[str, int] = {name: index + 1 for index, name in enumerate(self.class_names)}
        self.transform = transform

    def __len__(self) -> int:
        return len(self.pairs)

    def __getitem__(self, index: int) -> Tuple[torch.Tensor, Dict[str, torch.Tensor]]:
        pair = self.pairs[index]
        image = np.array(Image.open(pair.image).convert("RGB"), copy=True)
        mask_array = np.array(Image.open(pair.mask).convert("L"), copy=True) > 127
        masks = _connected_components(mask_array)
        if self.transform is not None:
            image, masks = self.transform(image, masks)
        image_tensor = torch.from_numpy(np.ascontiguousarray(image)).permute(2, 0, 1).float() / 255.0
        mask_tensor = torch.as_tensor(np.ascontiguousarray(masks), dtype=torch.uint8)
        boxes = _boxes_from_masks(mask_tensor)
        labels = torch.full((len(masks),), self.class_to_id[pair.class_name], dtype=torch.int64)
        area = (boxes[:, 3] - boxes[:, 1]) * (boxes[:, 2] - boxes[:, 0])
        return image_tensor, {"boxes": boxes, "labels": labels, "masks": mask_tensor, "image_id": torch.tensor([index]), "area": area, "iscrowd": torch.zeros((len(masks),), dtype=torch.int64)}


def _connected_components(binary_mask: np.ndarray) -> np.ndarray:
    import cv2
    count, component_map = cv2.connectedComponents(binary_mask.astype(np.uint8), connectivity=8)
    return np.stack([(component_map == component_id) for component_id in range(1, count)], axis=0).astype(np.uint8)


def _boxes_from_masks(masks: torch.Tensor) -> torch.Tensor:
    boxes = []
    for mask in masks:
        ys, xs = torch.where(mask > 0)
        boxes.append(torch.tensor([xs.min(), ys.min(), xs.max() + 1, ys.max() + 1], dtype=torch.float32))
    return torch.stack(boxes) if boxes else torch.zeros((0, 4), dtype=torch.float32)


class HorizontalFlip:
    def __init__(self, probability: float = 0.5) -> None:
        self.probability = probability

    def __call__(self, image: np.ndarray, masks: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        if np.random.random() < self.probability:
            return np.ascontiguousarray(image[:, ::-1]), np.ascontiguousarray(masks[:, :, ::-1])
        return image, masks


class Compose:
    def __init__(self, *transforms: Callable) -> None:
        self.transforms = transforms

    def __call__(self, image: np.ndarray, masks: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        for transform in self.transforms:
            image, masks = transform(image, masks)
        return image, masks


def collate_fn(batch):
    return tuple(zip(*batch))
