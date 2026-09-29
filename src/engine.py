"""Loops de treino e validacao."""

import torch


def train_one_epoch(model, optimizer, loader, device, epoch, print_freq=20):
    model.train()
    total = 0.0
    for step, (images, targets) in enumerate(loader):
        images = [image.to(device) for image in images]
        targets = [{key: value.to(device) for key, value in target.items()} for target in targets]
        loss_dict = model(images, targets)
        loss = sum(loss_dict.values())
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        optimizer.step()
        total += loss.item()
        if step % print_freq == 0:
            details = ", ".join(f"{key}={value.item():.4f}" for key, value in loss_dict.items())
            print(f"epoca {epoch} passo {step}/{len(loader)} loss={loss.item():.4f} ({details})")
    return total / max(1, len(loader))


@torch.no_grad()
def evaluate_loss(model, loader, device):
    model.train()  # TorchVision retorna losses no modo treino.
    total = 0.0
    for images, targets in loader:
        images = [image.to(device) for image in images]
        targets = [{key: value.to(device) for key, value in target.items()} for target in targets]
        total += sum(model(images, targets).values()).item()
    return total / max(1, len(loader))
