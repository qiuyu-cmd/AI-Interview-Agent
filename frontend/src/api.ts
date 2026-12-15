export async function api(path: string, data?: unknown) {
  const r = await fetch(
    "/api/" + path,
    data === undefined
      ? {}
      : {
          method: "POST",
          headers:
            data instanceof File ? {} : { "Content-Type": "application/json" },
          body: data instanceof File ? data : JSON.stringify(data),
        },
  );
  const obj = await r.json();
  if (!r.ok)
    throw new Error(
      typeof obj.detail === "string"
        ? obj.detail
        : "请检查填写内容，稍后重试。",
    );
  return obj;
}
