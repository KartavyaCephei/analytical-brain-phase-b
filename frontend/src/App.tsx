import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { Questions } from "./features/questions/shell/Questions";

export function App() {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false } } }));
  return (
    <QueryClientProvider client={client}>
      <Questions />
    </QueryClientProvider>
  );
}
