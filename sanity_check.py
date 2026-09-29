#!/usr/bin/env python3
"""Valida dataset, targets, DataLoader e arquitetura antes do treino."""

import argparse
from pathlib import Path

import torch
from torch.utils.data import DataLoader

from src.dataset import BrazilianFoodDataset, collate_fn, validate_dataset
from src.model import get_model
from src.visualization import save_example


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", default="Brazilian food images/training_set")
    parser.add_argument("--output", default="outputs/sanity_check.png")
    args = parser.parse_args()
    pairs, classes = validate_dataset(args.data_root)
    dataset = BrazilianFoodDataset(pairs, classes)
    image, target = dataset[0]
    assert image.ndim == 3 and target["boxes"].shape[1] == 4
    loader = DataLoader(dataset, batch_size=2, collate_fn=collate_fn)
    images, targets = next(iter(loader))
    assert len(images) <= 2 and len(targets) == len(images)
    model = get_model(num_classes=21, pretrained=False)
    model.eval()
    with torch.no_grad():
        predictions = model([image])
    save_example(image, target, pairs[0].class_name, args.output)
    print(f"OK: {len(pairs)} pares, {len(classes)} classes, {len(predictions)} predicao(oes)")
    print(f"Exemplo visual salvo em {Path(args.output)}")


if __name__ == "__main__":
    main()
