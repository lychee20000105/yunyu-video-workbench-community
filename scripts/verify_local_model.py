from yunyu_shortvideo_factory.llm import classify_segments_with_api, ollama_status


def main() -> None:
    status = ollama_status()
    if not status["ok"]:
        raise RuntimeError(status["message"])

    segments = [
        {"text": "\u5ba2\u6237\u5230\u5e97\u4ee5\u540e\uff0c\u6211\u4f1a\u5148\u548c\u5979\u6c9f\u901a\u62cd\u6444\u9700\u6c42\u3002"},
        {"text": "\u540e\u671f\u4fee\u56fe\u8c03\u8272\u7684\u65f6\u5019\uff0c\u6211\u4f1a\u4e00\u5f20\u4e00\u5f20\u770b\u7ec6\u8282\u3002"},
    ]
    categories = ["\u5ba2\u6237\u5230\u5e97", "\u5ba2\u6237\u6c9f\u901a", "\u4fee\u56fe\u8c03\u8272", "\u95e8\u5e97\u5185\u666f", "\u53bf\u57ce\u8857\u9053"]
    labels, message, source = classify_segments_with_api(segments, categories)
    if source not in {"llm_local", "llm_local_fallback"}:
        raise RuntimeError(f"Expected local model classification, got {source}: {message}")
    if not labels:
        raise RuntimeError(f"Expected classification labels, got none: {message}")
    if labels.get(1, [None])[0] != "\u4fee\u56fe\u8c03\u8272":
        raise RuntimeError(f"Unexpected local model labels: {labels}")
    if any(len(options) > 3 for options in labels.values()):
        raise RuntimeError(f"Expected at most 3 labels per segment: {labels}")

    print("OK")
    print(status["model"])
    print(source)
    print(message)
    print(labels)


if __name__ == "__main__":
    main()
