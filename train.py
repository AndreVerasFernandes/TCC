#!/usr/bin/env python3
"""Treina Mask R-CNN para as 20 classes do Brazilian Food Images."""

import argparse
import random
from pathlib import Path

import numpy as np
import torch
from torch.utils.data import DataLoader, random_split

from src.dataset import BrazilianFoodDataset, Compose, HorizontalFlip, collate_fn, validate_dataset
from src.engine import evaluate_loss, train_one_epoch
from src.model import get_model
from src.visualization import save_example


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", default="Brazilian food images/training_set")
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--checkpoint-dir", default="checkpoints")
    parser.add_argument("--resume", default=None, help="Checkpoint .pth para continuar")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--lr", type=float, default=0.005)
    return parser.parse_args()


def main():
    args = parse_args()
    set_seed(args.seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"Dispositivo: {device}")

    pairs, class_names = validate_dataset(args.data_root)
    dataset = BrazilianFoodDataset(pairs, class_names)
    train_size = int(0.8 * len(dataset))
    valid_size = len(dataset) - train_size
    train_base, valid_base = random_split(dataset, [train_size, valid_size], generator=torch.Generator().manual_seed(args.seed))
    train_dataset = BrazilianFoodDataset([dataset.pairs[i] for i in train_base.indices], class_names, Compose(HorizontalFlip()))
    valid_dataset = BrazilianFoodDataset([dataset.pairs[i] for i in valid_base.indices], class_names)
    train_loader = DataLoader(train_dataset, batch_size=args.batch_size, shuffle=True, num_workers=args.workers, collate_fn=collate_fn)
    valid_loader = DataLoader(valid_dataset, batch_size=args.batch_size, shuffle=False, num_workers=args.workers, collate_fn=collate_fn)

    model = get_model(num_classes=len(class_names) + 1, pretrained=True).to(device)
    params = [parameter for parameter in model.parameters() if parameter.requires_grad]
    optimizer = torch.optim.SGD(params, lr=args.lr, momentum=0.9, weight_decay=0.0005)
    scheduler = torch.optim.lr_scheduler.StepLR(optimizer, step_size=3, gamma=0.1)
    start_epoch, best_loss = 1, float("inf")
    if args.resume:
        checkpoint = torch.load(args.resume, map_location=device)
        model.load_state_dict(checkpoint["model"])
        optimizer.load_state_dict(checkpoint["optimizer"])
        scheduler.load_state_dict(checkpoint["scheduler"])
        start_epoch = checkpoint["epoch"] + 1
        best_loss = checkpoint.get("best_loss", best_loss)
        print(f"Retomando na epoca {start_epoch}")

    checkpoint_dir = Path(args.checkpoint_dir)
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    save_example(*dataset[0], dataset.pairs[0].class_name, "outputs/example.png")
    for epoch in range(start_epoch, args.epochs + 1):
        train_loss = train_one_epoch(model, optimizer, train_loader, device, epoch)
        valid_loss = evaluate_loss(model, valid_loader, device)
        scheduler.step()
        print(f"epoca {epoch}: train_loss={train_loss:.4f} valid_loss={valid_loss:.4f}")
        state = {"epoch": epoch, "model": model.state_dict(), "optimizer": optimizer.state_dict(), "scheduler": scheduler.state_dict(), "best_loss": best_loss, "classes": class_names}
        torch.save(state, checkpoint_dir / "last.pth")
        if valid_loss < best_loss:
            best_loss = valid_loss
            state["best_loss"] = best_loss
            torch.save(state, checkpoint_dir / "best.pth")
            print(f"Melhor modelo salvo: {checkpoint_dir / 'best.pth'}")


if __name__ == "__main__":
    main()
