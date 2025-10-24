const response = await fetch(
  "https://cdn.pubtranxzyzz.store/hen/5645/84/68e686e0bbffc.jpg"
);
// print content type
console.log(response.headers.get("content-type"));
console.log(response.status);
// body
const body = await response.text();
console.log(body);
