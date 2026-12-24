import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { go } from "./features/questions/shell/route";
import { Questions } from "./features/questions/shell/Questions";
import { useAuth } from "./state/auth";

/** Everything starts again for another user: the loaded data, open dialogs, typed text and the address. */
export function App() {
  const session = useAuth((s) => s.session);
  return <Session key={session} first={session === 0} />;
}

function Session({ first }: { first: boolean }) {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false } } }));
  useEffect(() => {
    if (!first) go("ask");
  }, [first]);
  return (
    <QueryClientProvider client={client}>
      <Questions />
    </QueryClientProvider>
  );
}
