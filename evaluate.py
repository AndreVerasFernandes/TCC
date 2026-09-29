#!/usr/bin/env python3
"""Avalia um checkpoint e salva metricas/figuras para o conjunto de validacao."""

import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch
from torch.utils.data import DataLoader, random_split

from src.dataset import BrazilianFoodDataset, collate_fn, validate_dataset
from src.model import get_model


def box_iou(first_box, second_box):
    left = max(first_box[0], second_box[0])
    top = max(first_box[1], second_box[1])
    right = min(first_box[2], second_box[2])
    bottom = min(first_box[3], second_box[3])
    intersection = max(0.0, right - left) * max(0.0, bottom - top)
    first_area = max(0.0, first_box[2] - first_box[0]) * max(0.0, first_box[3] - first_box[1])
    second_area = max(0.0, second_box[2] - second_box[0]) * max(0.0, second_box[3] - second_box[1])
    union = first_area + second_area - intersection
    return intersection / union if union else 0.0


def match_predictions(target, prediction, score_threshold, iou_threshold):
    """Faz matching guloso por score e retorna TP/FP/FN e confusoes."""
    target_boxes = target["boxes"].numpy()
    target_labels = target["labels"].numpy()
    scores = prediction["scores"].detach().cpu().numpy()
    keep = scores >= score_threshold
    prediction_boxes = prediction["boxes"].detach().cpu().numpy()[keep]
    prediction_labels = prediction["labels"].detach().cpu().numpy()[keep]
    prediction_scores = scores[keep]
    order = np.argsort(-prediction_scores)
    used_targets = set()
    matches = []
    for prediction_index in order:
        best_target = None
        best_iou = 0.0
        for target_index, target_box in enumerate(target_boxes):
            if target_index not in used_targets:
                candidate_iou = box_iou(prediction_boxes[prediction_index], target_box)
                if candidate_iou > best_iou:
                    best_iou, best_target = candidate_iou, target_index
        if best_target is not None and best_iou >= iou_threshold:
            used_targets.add(best_target)
            matches.append((target_labels[best_target], prediction_labels[prediction_index], prediction_scores[prediction_index], best_iou, prediction_boxes[prediction_index], int(prediction_index), int(best_target)))
        else:
            matches.append((0, prediction_labels[prediction_index], prediction_scores[prediction_index], 0.0, prediction_boxes[prediction_index], int(prediction_index), None))
    false_negatives = [(label, 0, 0.0, 0.0, target_boxes[index], None, int(index)) for index, label in enumerate(target_labels) if index not in used_targets]
    return matches, false_negatives


def collect_results(model, loader, device, score_threshold, iou_threshold, output_dir, class_names, max_examples):
    class_count = len(class_names) + 1
    confusion = np.zeros((class_count, class_count), dtype=np.int64)
    records = []
    class_detections = {class_id: [] for class_id in range(1, class_count)}
    class_truth_count = np.zeros(class_count, dtype=np.int64)
    segmentation_ious = []
    example_count = 0
    model.eval()
    with torch.no_grad():
        for images, targets in loader:
            predictions = model([image.to(device) for image in images])
            for image, target, prediction in zip(images, targets, predictions):
                matches, false_negatives = match_predictions(target, prediction, score_threshold, iou_threshold)
                class_truth_count += np.bincount(target["labels"].numpy(), minlength=class_count)
                for actual, predicted, score, overlap, predicted_box, prediction_index, target_index in matches:
                    confusion[actual, predicted] += 1
                    class_detections.setdefault(int(predicted), []).append((float(score), int(actual == predicted and actual != 0)))
                    records.append({"actual": class_names[actual - 1] if actual else "background", "predicted": class_names[predicted - 1] if predicted else "background", "score": float(score), "box_iou": float(overlap)})
                for actual, predicted, score, overlap, missed_box, prediction_index, target_index in false_negatives:
                    confusion[actual, 0] += 1
                    records.append({"actual": class_names[actual - 1], "predicted": "background", "score": 0.0, "box_iou": 0.0})
                if example_count < max_examples:
                    save_evaluation_example(image, target, prediction, class_names, output_dir / f"example_{example_count:02d}.png", score_threshold)
                    example_count += 1
                for actual, predicted, _, overlap, predicted_box, prediction_index, target_index in matches:
                    if actual == predicted and actual != 0:
                        if target_index is not None and "masks" in prediction:
                            predicted_mask = prediction["masks"][prediction_index, 0].detach().cpu().numpy() > 0.5
                            target_mask = target["masks"][target_index].numpy().astype(bool)
                            union = np.logical_or(predicted_mask, target_mask).sum()
                            segmentation_ious.append(float(np.logical_and(predicted_mask, target_mask).sum() / union) if union else 0.0)
    return confusion, records, class_detections, class_truth_count, segmentation_ious


def save_evaluation_example(image, target, prediction, class_names, path, score_threshold):
    image_array = image.permute(1, 2, 0).numpy()
    figure, axes = plt.subplots(1, 2, figsize=(12, 5))
    axes[0].imshow(image_array)
    axes[0].set_title("Ground truth")
    for box, label in zip(target["boxes"], target["labels"]):
        x1, y1, x2, y2 = box.numpy()
        axes[0].plot([x1, x2, x2, x1, x1], [y1, y1, y2, y2, y1], "g-")
        axes[0].text(x1, y1, class_names[int(label) - 1], color="white", backgroundcolor="green")
    axes[1].imshow(image_array)
    axes[1].set_title("Predicoes")
    for box, label, score in zip(prediction["boxes"], prediction["labels"], prediction["scores"]):
        if score.item() < score_threshold:
            continue
        x1, y1, x2, y2 = box.detach().cpu().numpy()
        axes[1].plot([x1, x2, x2, x1, x1], [y1, y1, y2, y2, y1], "r-")
        axes[1].text(x1, y1, f"{class_names[int(label) - 1]} {score.item():.2f}", color="white", backgroundcolor="red")
    for axis in axes:
        axis.axis("off")
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=130)
    plt.close(figure)


def save_plots(confusion, class_names, class_detections, class_truth_count, output_dir):
    labels = ["background"] + list(class_names)
    figure, axis = plt.subplots(figsize=(12, 10))
    axis.imshow(confusion, cmap="Blues")
    axis.set(xticks=np.arange(len(labels)), yticks=np.arange(len(labels)), xticklabels=labels, yticklabels=labels, xlabel="Predito", ylabel="Real", title="Matriz de confusao (IoU >= 0.5)")
    axis.tick_params(axis="x", rotation=90)
    for row in range(len(labels)):
        for column in range(len(labels)):
            axis.text(column, row, confusion[row, column], ha="center", va="center", color="white" if confusion[row, column] > confusion.max() / 2 else "black")
    figure.tight_layout(); figure.savefig(output_dir / "confusion_matrix.png", dpi=150); plt.close(figure)

    confidence_values = np.linspace(0.01, 0.99, 99)
    precision_values, recall_values, f1_values = [], [], []
    for confidence in confidence_values:
        true_positive = false_positive = false_negative = 0
        for class_id, detections in class_detections.items():
            if class_id == 0:
                continue
            true_positive += sum(correct for score, correct in detections if score >= confidence)
            false_positive += sum(1 - correct for score, correct in detections if score >= confidence)
            false_negative += class_truth_count[class_id] - sum(correct for score, correct in detections if score >= confidence)
        precision_values.append(true_positive / (true_positive + false_positive) if true_positive + false_positive else 0.0)
        recall_values.append(true_positive / (true_positive + false_negative) if true_positive + false_negative else 0.0)
        f1_values.append(2 * precision_values[-1] * recall_values[-1] / (precision_values[-1] + recall_values[-1]) if precision_values[-1] + recall_values[-1] else 0.0)
    figure, axes = plt.subplots(1, 3, figsize=(15, 4))
    axes[0].plot(confidence_values, precision_values); axes[0].set_title("Box Precision")
    axes[1].plot(confidence_values, recall_values); axes[1].set_title("Box Recall")
    axes[2].plot(confidence_values, f1_values); axes[2].set_title("Box F1")
    for axis in axes:
        axis.set(xlabel="Limiar de confianca", ylim=(0, 1.05)); axis.grid(alpha=0.3)
    figure.tight_layout(); figure.savefig(output_dir / "box_metrics_curves.png", dpi=150); plt.close(figure)

    figure, axis = plt.subplots(figsize=(7, 5))
    axis.plot(recall_values, precision_values, label="micro")
    axis.set(xlabel="Recall", ylabel="Precision", xlim=(0, 1.05), ylim=(0, 1.05), title="Curva Precision-Recall")
    axis.grid(alpha=0.3); axis.legend(); figure.tight_layout(); figure.savefig(output_dir / "precision_recall_curve.png", dpi=150); plt.close(figure)
    return max(f1_values), max(precision_values), max(recall_values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", default="Brazilian food images/training_set")
    parser.add_argument("--checkpoint", default="checkpoints/best.pth")
    parser.add_argument("--output-dir", default="outputs/evaluation")
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--score-threshold", type=float, default=0.5)
    parser.add_argument("--iou-threshold", type=float, default=0.5)
    parser.add_argument("--examples", type=int, default=12)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    output_dir = Path(args.output_dir); output_dir.mkdir(parents=True, exist_ok=True)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    checkpoint = torch.load(args.checkpoint, map_location=device)
    pairs, detected_classes = validate_dataset(args.data_root)
    class_names = checkpoint.get("classes", detected_classes)
    dataset = BrazilianFoodDataset(pairs, class_names)
    _, validation_subset = random_split(dataset, [int(0.8 * len(dataset)), len(dataset) - int(0.8 * len(dataset))], generator=torch.Generator().manual_seed(args.seed))
    loader = DataLoader(validation_subset, batch_size=args.batch_size, shuffle=False, num_workers=args.workers, collate_fn=collate_fn)
    model = get_model(num_classes=len(class_names) + 1, pretrained=False).to(device)
    model.load_state_dict(checkpoint["model"])
    confusion, records, detections, truth_count, segmentation_ious = collect_results(model, loader, device, args.score_threshold, args.iou_threshold, output_dir, class_names, args.examples)
    best_f1, best_precision, best_recall = save_plots(confusion, class_names, detections, truth_count, output_dir)
    with (output_dir / "predictions.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=["actual", "predicted", "score", "box_iou"]); writer.writeheader(); writer.writerows(records)
    summary = {"checkpoint": args.checkpoint, "validation_images": len(validation_subset), "score_threshold": args.score_threshold, "iou_threshold": args.iou_threshold, "best_box_f1": best_f1, "best_box_precision": best_precision, "best_box_recall": best_recall, "mean_matched_mask_iou": float(np.mean(segmentation_ious)) if segmentation_ious else 0.0}
    (output_dir / "metrics.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"Resultados salvos em {output_dir}")


if __name__ == "__main__":
    main()