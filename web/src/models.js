// What each forecaster does, in words a store manager reads; the technical name stays in parentheses so it can be searched.
const WORDS = {
  autoets: "Suavizado estadístico por producto",
  lightgbm: "Aprendizaje automático con toda la cadena",
  "lightgbm-poisson": "Aprendizaje automático con toda la cadena, con los faltantes corregidos",
  "manager-last-week": "Repetir la semana pasada tal cual",
  "seasonal-naive": "La semana pasada, ajustada al día de la semana",
  "stockout-aware-naive": "La semana pasada, sin contar los días sin existencia",
};

export const modelName = (id) => (WORDS[id] ? `${WORDS[id]} (${id})` : id);
